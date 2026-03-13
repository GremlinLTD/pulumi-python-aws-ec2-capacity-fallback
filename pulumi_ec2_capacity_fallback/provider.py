"""Dynamic provider for resilient EC2 instance creation.

Handles automatic fallback across instance types and availability zones
when AWS returns capacity errors (InsufficientInstanceCapacity, Unsupported,
InstanceLimitExceeded).
"""

import time

import boto3
import pulumi
from pulumi.dynamic import (
    CreateResult,
    DiffResult,
    ReadResult,
    ResourceProvider,
    UpdateResult,
)
from botocore.exceptions import ClientError
from typing import Any, Dict, List, Optional, Set, Tuple

# Errors indicating capacity/availability issues, retryable with alternatives
CAPACITY_ERROR_CODES = {
    "InsufficientInstanceCapacity",
    "InstanceLimitExceeded",
    "Unsupported",
    "InsufficientFreeAddressesInSubnet",
}

IAM_PROPAGATION_MAX_RETRIES_DEFAULT = 2
IAM_PROPAGATION_DELAY_SECONDS_DEFAULT = 2


class ResilientInstanceProvider(ResourceProvider):
    def _get_client(self, region: str):
        return boto3.client("ec2", region_name=region)

    def _filter_subnets_by_az(
        self,
        subnet_ids: List[str],
        az_suffixes: Optional[List[str]],
        ec2,
    ) -> Tuple[List[str], Dict[str, str]]:
        """Filter subnets by AZ suffix and return (filtered_ids, subnet->az map)."""
        response = ec2.describe_subnets(SubnetIds=subnet_ids)
        subnet_az_map = {}
        filtered = []
        for s in response["Subnets"]:
            az = s["AvailabilityZone"]
            sid = s["SubnetId"]
            if az_suffixes is None or any(az.endswith(sfx) for sfx in az_suffixes):
                filtered.append(sid)
                subnet_az_map[sid] = az
        return filtered, subnet_az_map

    def _get_least_used_subnet(self, subnet_ids: List[str], ec2) -> str:
        """Select subnet with most available IPs."""
        response = ec2.describe_subnets(SubnetIds=subnet_ids)
        subnets = sorted(
            response["Subnets"],
            key=lambda s: s["AvailableIpAddressCount"],
            reverse=True,
        )
        return subnets[0]["SubnetId"]

    def _get_offered_combos(
        self,
        instance_types: List[str],
        subnet_az_map: Dict[str, str],
        ec2,
    ) -> List[Tuple[str, str, str]]:
        """Return ordered (type, subnet, az) combos where the type is offered.

        Uses describe_instance_type_offerings to pre-filter combinations,
        avoiding run_instances calls that would fail with 'Unsupported'.
        Types are tried in the caller's priority order.
        """
        unique_azs = list(set(subnet_az_map.values()))

        offered: Set[Tuple[str, str]] = set()
        paginator = ec2.get_paginator("describe_instance_type_offerings")
        pages = paginator.paginate(
            LocationType="availability-zone",
            Filters=[
                {"Name": "instance-type", "Values": instance_types},
                {"Name": "location", "Values": unique_azs},
            ],
        )
        for page in pages:
            for o in page["InstanceTypeOfferings"]:
                offered.add((o["InstanceType"], o["Location"]))

        combos = []
        for itype in instance_types:
            for subnet_id, az in subnet_az_map.items():
                if (itype, az) in offered:
                    combos.append((itype, subnet_id, az))
                else:
                    pulumi.log.info(
                        f"Skipping {itype} in {az} (not offered in this AZ)"
                    )

        return combos

    def _build_run_params(
        self, inputs: Dict[str, Any], instance_type: str, subnet_id: str
    ) -> Dict[str, Any]:
        """Build the boto3 run_instances parameters from provider inputs."""
        tags = inputs.get("tags", {})
        tag_specs = [
            {
                "ResourceType": "instance",
                "Tags": [{"Key": k, "Value": str(v)} for k, v in tags.items()],
            }
        ]

        # Build block device mapping from root_block_device config
        rbd = inputs.get("root_block_device", {})
        ebs_config = {
            "VolumeSize": int(rbd.get("volume_size", 8)),
            "VolumeType": rbd.get("volume_type", "gp3"),
            "Encrypted": rbd.get("encrypted", True),
            "DeleteOnTermination": rbd.get("delete_on_termination", True),
        }
        if rbd.get("iops"):
            ebs_config["Iops"] = int(rbd["iops"])
        if rbd.get("throughput"):
            ebs_config["Throughput"] = int(rbd["throughput"])

        params: Dict[str, Any] = {
            "ImageId": inputs["ami_id"],
            "InstanceType": instance_type,
            "SubnetId": subnet_id,
            "MinCount": 1,
            "MaxCount": 1,
            "SecurityGroupIds": inputs["security_group_ids"],
            "BlockDeviceMappings": [{"DeviceName": "/dev/sda1", "Ebs": ebs_config}],
            "TagSpecifications": tag_specs,
        }

        if inputs.get("instance_profile_name"):
            params["IamInstanceProfile"] = {"Name": inputs["instance_profile_name"]}
        if inputs.get("key_name"):
            params["KeyName"] = inputs["key_name"]
        if inputs.get("user_data"):
            params["UserData"] = inputs["user_data"]

        return params

    def create(self, inputs: Dict[str, Any]) -> CreateResult:
        region = inputs["region"]
        ec2 = self._get_client(region)

        instance_types = inputs["instance_types"]
        raw_subnet_ids = inputs["subnet_ids"]
        az_suffixes = inputs.get("az_suffixes")
        prefer_least_used = inputs.get("prefer_least_used_subnet", False)
        iam_max_retries = inputs.get("iam_propagation_max_retries", IAM_PROPAGATION_MAX_RETRIES_DEFAULT)
        iam_delay = inputs.get("iam_propagation_delay_seconds", IAM_PROPAGATION_DELAY_SECONDS_DEFAULT)

        # Filter subnets by AZ
        filtered_subnets, subnet_az_map = self._filter_subnets_by_az(
            raw_subnet_ids, az_suffixes, ec2
        )
        if not filtered_subnets:
            suffix_desc = ", ".join(az_suffixes) if az_suffixes else "any"
            raise Exception(f"No subnets available in AZs ending with [{suffix_desc}]")

        if prefer_least_used:
            least_used = self._get_least_used_subnet(filtered_subnets, ec2)
            filtered_subnets = [least_used]
            subnet_az_map = {k: v for k, v in subnet_az_map.items() if k == least_used}

        # Pre-filter to combinations where the type is actually offered
        combos = self._get_offered_combos(instance_types, subnet_az_map, ec2)
        if not combos:
            all_types = ", ".join(instance_types)
            all_azs = ", ".join(set(subnet_az_map.values()))
            raise Exception(
                f"No instance type offered in target AZs. "
                f"Types: {all_types}, AZs: {all_azs}"
            )

        # Try each combo until one launches successfully
        last_error = None
        attempts = []

        for instance_type, subnet_id, az in combos:
            try:
                pulumi.log.info(f"Attempting to launch {instance_type} in {az}...")
                params = self._build_run_params(inputs, instance_type, subnet_id)

                response = None
                for attempt in range(iam_max_retries):
                    try:
                        response = ec2.run_instances(**params)
                        break
                    except ClientError as iam_err:
                        if iam_err.response["Error"]["Code"] == "InvalidParameterValue" \
                                and "iamInstanceProfile" in str(iam_err):
                            if attempt < iam_max_retries - 1:
                                pulumi.log.info(
                                    f"IAM instance profile not yet available, "
                                    f"retrying in {iam_delay}s "
                                    f"(attempt {attempt + 1}/{iam_max_retries})..."
                                )
                                time.sleep(iam_delay)
                                continue
                        raise

                instance_id = response["Instances"][0]["InstanceId"]
                pulumi.log.info(
                    f"Instance {instance_id} launching as {instance_type} in {az}"
                )

                # Wait for running state to get private IP
                waiter = ec2.get_waiter("instance_running")
                waiter.wait(
                    InstanceIds=[instance_id],
                    WaiterConfig={"Delay": 5, "MaxAttempts": 120},
                )

                # Get final instance details
                desc = ec2.describe_instances(InstanceIds=[instance_id])
                inst = desc["Reservations"][0]["Instances"][0]

                if instance_type != instance_types[0]:
                    pulumi.log.warn(
                        f"Launched with fallback type {instance_type} "
                        f"(primary {instance_types[0]} had no capacity)"
                    )
                else:
                    pulumi.log.info(f"Successfully launched {instance_type} in {az}")

                return CreateResult(
                    id_=instance_id,
                    outs={
                        **inputs,
                        "instance_id": instance_id,
                        "private_ip": inst.get("PrivateIpAddress", ""),
                        "public_ip": inst.get("PublicIpAddress", ""),
                        "availability_zone": az,
                        "launched_instance_type": instance_type,
                        "launched_subnet_id": subnet_id,
                    },
                )

            except ClientError as e:
                error_code = e.response["Error"]["Code"]
                if error_code in CAPACITY_ERROR_CODES:
                    pulumi.log.warn(
                        f"Cannot launch {instance_type} in {az}: "
                        f"{error_code}, trying next option..."
                    )
                    last_error = e
                    attempts.append(f"{instance_type} in {az}")
                    continue
                raise

        all_attempts = ", ".join(attempts)
        raise Exception(
            f"Failed to launch instance after trying all type/AZ combinations. "
            f"Attempted: {all_attempts}. Last error: {last_error}"
        )

    def diff(
        self, id: str, old_outputs: Dict[str, Any], new_inputs: Dict[str, Any]
    ) -> DiffResult:
        replaces = []

        # Only these changes require instance replacement
        if old_outputs.get("ami_id") != new_inputs.get("ami_id"):
            replaces.append("ami_id")
        if old_outputs.get("key_name") != new_inputs.get("key_name"):
            replaces.append("key_name")
        if old_outputs.get("user_data") != new_inputs.get("user_data"):
            replaces.append("user_data")

        old_rbd = old_outputs.get("root_block_device", {})
        new_rbd = new_inputs.get("root_block_device", {})
        if old_rbd.get("volume_size") != new_rbd.get("volume_size"):
            replaces.append("root_block_device.volume_size")

        # Tags and security groups can be updated in place
        has_changes = bool(replaces)
        if old_outputs.get("tags") != new_inputs.get("tags"):
            has_changes = True
        if sorted(old_outputs.get("security_group_ids", [])) != sorted(
            new_inputs.get("security_group_ids", [])
        ):
            has_changes = True

        # instance_types and subnet_ids changes do NOT trigger replacement.
        # Existing instances keep their launched type and subnet.

        return DiffResult(
            changes=has_changes,
            replaces=replaces,
            stables=[
                "instance_id",
                "launched_instance_type",
                "launched_subnet_id",
                "private_ip",
                "availability_zone",
            ],
            delete_before_replace=True,
        )

    def update(
        self,
        id: str,
        old_outputs: Dict[str, Any],
        new_inputs: Dict[str, Any],
    ) -> UpdateResult:
        region = new_inputs["region"]
        ec2 = self._get_client(region)

        # Update tags if changed
        old_tags = old_outputs.get("tags", {})
        new_tags = new_inputs.get("tags", {})
        if old_tags != new_tags:
            removed_keys = set(old_tags.keys()) - set(new_tags.keys())
            if removed_keys:
                ec2.delete_tags(
                    Resources=[id],
                    Tags=[{"Key": k} for k in removed_keys],
                )
            if new_tags:
                ec2.create_tags(
                    Resources=[id],
                    Tags=[{"Key": k, "Value": str(v)} for k, v in new_tags.items()],
                )

        # Update security groups if changed
        old_sgs = sorted(old_outputs.get("security_group_ids", []))
        new_sgs = sorted(new_inputs.get("security_group_ids", []))
        if old_sgs != new_sgs:
            ec2.modify_instance_attribute(
                InstanceId=id, Groups=new_inputs["security_group_ids"]
            )

        return UpdateResult(
            outs={
                **new_inputs,
                "instance_id": id,
                "private_ip": old_outputs["private_ip"],
                "public_ip": old_outputs.get("public_ip", ""),
                "availability_zone": old_outputs["availability_zone"],
                "launched_instance_type": old_outputs["launched_instance_type"],
                "launched_subnet_id": old_outputs["launched_subnet_id"],
            }
        )

    def delete(self, id: str, props: Dict[str, Any]):
        ec2 = self._get_client(props["region"])
        try:
            ec2.terminate_instances(InstanceIds=[id])
            waiter = ec2.get_waiter("instance_terminated")
            waiter.wait(
                InstanceIds=[id],
                WaiterConfig={"Delay": 10, "MaxAttempts": 60},
            )
        except ClientError as e:
            if "InvalidInstanceID.NotFound" not in str(e):
                raise

    def read(self, id: str, props: Dict[str, Any]) -> ReadResult:
        ec2 = self._get_client(props["region"])
        try:
            response = ec2.describe_instances(InstanceIds=[id])
            if not response["Reservations"]:
                return ReadResult(id_="", outs={})

            instance = response["Reservations"][0]["Instances"][0]
            state = instance["State"]["Name"]

            if state in ("terminated", "shutting-down"):
                return ReadResult(id_="", outs={})

            return ReadResult(
                id_=id,
                outs={
                    **props,
                    "instance_id": id,
                    "private_ip": instance.get("PrivateIpAddress", ""),
                    "public_ip": instance.get("PublicIpAddress", ""),
                    "availability_zone": instance["Placement"]["AvailabilityZone"],
                    "launched_instance_type": instance["InstanceType"],
                    "launched_subnet_id": instance["SubnetId"],
                },
            )
        except ClientError as e:
            if "InvalidInstanceID.NotFound" in str(e):
                return ReadResult(id_="", outs={})
            raise
