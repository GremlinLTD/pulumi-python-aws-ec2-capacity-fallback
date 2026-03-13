"""Resilient EC2 instance component resource.

Wraps the dynamic provider in a Pulumi ComponentResource for a clean
user-facing API with typed outputs.
"""

import pulumi
from pulumi.dynamic import Resource
from typing import Any, Dict, Optional

from .provider import ResilientInstanceProvider
from .types import ResilientInstanceArgs


class ResilientInstance(Resource):
    """EC2 instance with automatic fallback across instance types and AZs.

    On create, tries each instance type in priority order across available
    subnets/AZs. If a launch fails with InsufficientInstanceCapacity or
    similar capacity errors, automatically tries the next type/AZ combination.

    Once created, the instance type is locked. Re-running ``pulumi up`` with
    different type preferences will not replace the instance. Use
    ``pulumi up --replace <urn>`` to force recreation with current preferences.

    Example::

        instance = ResilientInstance(
            "my-gpu-node",
            args=ResilientInstanceArgs(
                instance_types=["g6.xlarge", "g6e.xlarge", "g5.xlarge"],
                subnet_ids=["subnet-abc123", "subnet-def456"],
                ami_id="ami-0123456789abcdef0",
                security_group_ids=["sg-abc123"],
                instance_profile_name="my-profile",
                tags={"Name": "my-gpu-node", "Environment": "dev"},
            ),
            region="us-east-1",
        )

        pulumi.export("instance_id", instance.instance_id)
        pulumi.export("launched_type", instance.launched_instance_type)
    """

    instance_id: pulumi.Output[str]
    private_ip: pulumi.Output[str]
    public_ip: pulumi.Output[str]
    availability_zone: pulumi.Output[str]
    launched_instance_type: pulumi.Output[str]
    launched_subnet_id: pulumi.Output[str]

    def __init__(
        self,
        name: str,
        args: ResilientInstanceArgs,
        region: str,
        opts: Optional[pulumi.ResourceOptions] = None,
    ):
        """Create a resilient EC2 instance.

        Args:
            name: Pulumi resource name.
            args: Instance configuration.
            region: AWS region to launch in.
            opts: Pulumi resource options.
        """
        props = self._build_props(args, region)

        super().__init__(
            ResilientInstanceProvider(),
            name,
            {
                "instance_id": None,
                "private_ip": None,
                "public_ip": None,
                "availability_zone": None,
                "launched_instance_type": None,
                "launched_subnet_id": None,
                **props,
            },
            opts,
        )

    @staticmethod
    def _build_props(args: ResilientInstanceArgs, region: str) -> Dict[str, Any]:
        """Convert typed args to the dict expected by the provider."""
        return {
            "instance_types": args.instance_types,
            "subnet_ids": args.subnet_ids,
            "ami_id": args.ami_id,
            "security_group_ids": args.security_group_ids,
            "instance_profile_name": args.instance_profile_name,
            "key_name": args.key_name,
            "root_block_device": {
                "volume_size": args.root_block_device.volume_size,
                "volume_type": args.root_block_device.volume_type,
                "encrypted": args.root_block_device.encrypted,
                "delete_on_termination": args.root_block_device.delete_on_termination,
                "iops": args.root_block_device.iops,
                "throughput": args.root_block_device.throughput,
            },
            "user_data": args.user_data,
            "tags": args.tags,
            "az_suffixes": args.az_suffixes,
            "prefer_least_used_subnet": args.prefer_least_used_subnet,
            "iam_propagation_max_retries": args.iam_propagation_max_retries,
            "iam_propagation_delay_seconds": args.iam_propagation_delay_seconds,
            "region": region,
        }


class ResilientInstanceRaw(Resource):
    """Lower-level API accepting a plain dict instead of ResilientInstanceArgs.

    Useful when inputs contain Pulumi Outputs that need to be resolved
    by the framework (e.g. subnet IDs from another resource's output).

    Example::

        instance = ResilientInstanceRaw(
            "my-node",
            props={
                "instance_types": ["m7i.xlarge", "m6i.xlarge"],
                "subnet_ids": vpc.subnet_ids,  # Output[List[str]]
                "ami_id": ami.id,               # Output[str]
                "security_group_ids": [sg.id],
                "region": "us-east-1",
                "tags": {"Name": "my-node"},
            },
        )
    """

    instance_id: pulumi.Output[str]
    private_ip: pulumi.Output[str]
    public_ip: pulumi.Output[str]
    availability_zone: pulumi.Output[str]
    launched_instance_type: pulumi.Output[str]
    launched_subnet_id: pulumi.Output[str]

    def __init__(
        self,
        name: str,
        props: Dict[str, Any],
        opts: Optional[pulumi.ResourceOptions] = None,
    ):
        super().__init__(
            ResilientInstanceProvider(),
            name,
            {
                "instance_id": None,
                "private_ip": None,
                "public_ip": None,
                "availability_zone": None,
                "launched_instance_type": None,
                "launched_subnet_id": None,
                **props,
            },
            opts,
        )
