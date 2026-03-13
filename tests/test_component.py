"""Unit tests for the resilient EC2 component.

Tests the provider logic using mocked boto3 calls. Does not require
real AWS credentials or running Pulumi.
"""

import pytest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

from pulumi_ec2_capacity_fallback.provider import (
    ResilientInstanceProvider,
    CAPACITY_ERROR_CODES,
)


@pytest.fixture
def provider():
    return ResilientInstanceProvider()


@pytest.fixture
def base_inputs():
    return {
        "instance_types": ["g6.xlarge", "g5.xlarge"],
        "subnet_ids": ["subnet-aaa", "subnet-bbb"],
        "ami_id": "ami-123",
        "security_group_ids": ["sg-123"],
        "instance_profile_name": "profile-1",
        "key_name": "my-key",
        "root_block_device": {
            "volume_size": 50,
            "volume_type": "gp3",
            "encrypted": True,
            "delete_on_termination": True,
        },
        "user_data": "#!/bin/bash\necho hello",
        "tags": {"Name": "test-instance", "Env": "dev"},
        "az_suffixes": ["a", "b"],
        "prefer_least_used_subnet": False,
        "region": "us-east-1",
    }


def _make_client_error(code: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": f"Mock {code}"}},
        "RunInstances",
    )


def _mock_ec2_client(
    subnets=None,
    offerings=None,
    run_responses=None,
    run_errors=None,
):
    """Build a mock EC2 client.

    Args:
        subnets: List of dicts with SubnetId, AvailabilityZone, AvailableIpAddressCount
        offerings: List of dicts with InstanceType, Location
        run_responses: List of run_instances return values (one per call)
        run_errors: List of exceptions to raise on run_instances calls
    """
    client = MagicMock()

    # describe_subnets
    if subnets:
        client.describe_subnets.return_value = {"Subnets": subnets}

    # describe_instance_type_offerings (paginator)
    if offerings is not None:
        page = {"InstanceTypeOfferings": offerings}
        paginator = MagicMock()
        paginator.paginate.return_value = [page]
        client.get_paginator.return_value = paginator

    # run_instances
    if run_responses:
        client.run_instances.side_effect = run_responses
    elif run_errors:
        client.run_instances.side_effect = run_errors

    # describe_instances (for post-launch read)
    client.describe_instances.return_value = {
        "Reservations": [
            {
                "Instances": [
                    {
                        "InstanceId": "i-launched",
                        "PrivateIpAddress": "10.0.1.5",
                        "PublicIpAddress": "",
                        "Placement": {"AvailabilityZone": "us-east-1a"},
                        "InstanceType": "g6.xlarge",
                        "SubnetId": "subnet-aaa",
                        "State": {"Name": "running"},
                    }
                ]
            }
        ]
    }

    # waiter
    waiter = MagicMock()
    client.get_waiter.return_value = waiter

    return client


class TestSubnetFiltering:
    def test_filters_to_az_a_and_b(self, provider):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-a",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
                {
                    "SubnetId": "subnet-b",
                    "AvailabilityZone": "us-east-1b",
                    "AvailableIpAddressCount": 100,
                },
                {
                    "SubnetId": "subnet-c",
                    "AvailabilityZone": "us-east-1c",
                    "AvailableIpAddressCount": 100,
                },
            ]
        )
        filtered, az_map = provider._filter_subnets_by_az(
            ["subnet-a", "subnet-b", "subnet-c"], ["a", "b"], ec2
        )
        assert set(filtered) == {"subnet-a", "subnet-b"}
        assert "subnet-c" not in az_map

    def test_no_filter_when_suffixes_none(self, provider):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-a",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
                {
                    "SubnetId": "subnet-c",
                    "AvailabilityZone": "us-east-1c",
                    "AvailableIpAddressCount": 100,
                },
            ]
        )
        filtered, az_map = provider._filter_subnets_by_az(
            ["subnet-a", "subnet-c"], None, ec2
        )
        assert set(filtered) == {"subnet-a", "subnet-c"}

    def test_least_used_subnet(self, provider):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-a",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 10,
                },
                {
                    "SubnetId": "subnet-b",
                    "AvailabilityZone": "us-east-1b",
                    "AvailableIpAddressCount": 200,
                },
            ]
        )
        result = provider._get_least_used_subnet(["subnet-a", "subnet-b"], ec2)
        assert result == "subnet-b"


class TestOfferingsCheck:
    def test_filters_unavailable_combos(self, provider):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-a",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g5.xlarge", "Location": "us-east-1a"},
                # g6.xlarge NOT offered in us-east-1a
            ],
        )
        combos = provider._get_offered_combos(
            ["g6.xlarge", "g5.xlarge"],
            {"subnet-a": "us-east-1a"},
            ec2,
        )
        assert len(combos) == 1
        assert combos[0] == ("g5.xlarge", "subnet-a", "us-east-1a")

    def test_preserves_priority_order(self, provider):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-a",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g6.xlarge", "Location": "us-east-1a"},
                {"InstanceType": "g5.xlarge", "Location": "us-east-1a"},
            ],
        )
        combos = provider._get_offered_combos(
            ["g6.xlarge", "g5.xlarge"],
            {"subnet-a": "us-east-1a"},
            ec2,
        )
        assert combos[0][0] == "g6.xlarge"
        assert combos[1][0] == "g5.xlarge"


class TestCreateWithFallback:
    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_primary_type_succeeds(self, mock_get_client, provider, base_inputs):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
                {
                    "SubnetId": "subnet-bbb",
                    "AvailabilityZone": "us-east-1b",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g6.xlarge", "Location": "us-east-1a"},
                {"InstanceType": "g6.xlarge", "Location": "us-east-1b"},
                {"InstanceType": "g5.xlarge", "Location": "us-east-1a"},
            ],
            run_responses=[
                {"Instances": [{"InstanceId": "i-primary"}]},
            ],
        )
        mock_get_client.return_value = ec2
        result = provider.create(base_inputs)
        assert result.id == "i-primary"

        # run_instances should have been called with g6.xlarge (primary)
        call_args = ec2.run_instances.call_args
        assert call_args.kwargs["InstanceType"] == "g6.xlarge"

    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_fallback_on_capacity_error(self, mock_get_client, provider, base_inputs):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
                {
                    "SubnetId": "subnet-bbb",
                    "AvailabilityZone": "us-east-1b",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g6.xlarge", "Location": "us-east-1a"},
                {"InstanceType": "g5.xlarge", "Location": "us-east-1a"},
            ],
        )
        # First call fails with capacity error, second succeeds
        ec2.run_instances.side_effect = [
            _make_client_error("InsufficientInstanceCapacity"),
            {"Instances": [{"InstanceId": "i-fallback"}]},
        ]
        mock_get_client.return_value = ec2
        result = provider.create(base_inputs)
        assert result.id == "i-fallback"

        # Second call should use g5.xlarge
        second_call = ec2.run_instances.call_args_list[1]
        assert second_call.kwargs["InstanceType"] == "g5.xlarge"

    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_all_combos_exhausted_raises(self, mock_get_client, provider, base_inputs):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g6.xlarge", "Location": "us-east-1a"},
                {"InstanceType": "g5.xlarge", "Location": "us-east-1a"},
            ],
        )
        ec2.run_instances.side_effect = [
            _make_client_error("InsufficientInstanceCapacity"),
            _make_client_error("InsufficientInstanceCapacity"),
        ]
        mock_get_client.return_value = ec2

        with pytest.raises(Exception, match="Failed to launch instance"):
            provider.create(base_inputs)

    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_no_subnets_in_target_azs_raises(
        self, mock_get_client, provider, base_inputs
    ):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1c",
                    "AvailableIpAddressCount": 100,
                },
            ],
        )
        mock_get_client.return_value = ec2

        with pytest.raises(Exception, match="No subnets available"):
            provider.create(base_inputs)

    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_no_types_offered_raises(self, mock_get_client, provider, base_inputs):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[],  # Nothing offered
        )
        mock_get_client.return_value = ec2

        with pytest.raises(Exception, match="No instance type offered"):
            provider.create(base_inputs)

    @patch.object(ResilientInstanceProvider, "_get_client")
    def test_non_capacity_error_reraised(self, mock_get_client, provider, base_inputs):
        ec2 = _mock_ec2_client(
            subnets=[
                {
                    "SubnetId": "subnet-aaa",
                    "AvailabilityZone": "us-east-1a",
                    "AvailableIpAddressCount": 100,
                },
            ],
            offerings=[
                {"InstanceType": "g6.xlarge", "Location": "us-east-1a"},
            ],
        )
        ec2.run_instances.side_effect = _make_client_error("UnauthorizedOperation")
        mock_get_client.return_value = ec2

        with pytest.raises(ClientError) as exc_info:
            provider.create(base_inputs)
        assert exc_info.value.response["Error"]["Code"] == "UnauthorizedOperation"


class TestDiff:
    def test_no_changes(self, provider):
        props = {
            "ami_id": "ami-1",
            "key_name": "k",
            "user_data": "u",
            "root_block_device": {"volume_size": 50},
            "tags": {"a": "1"},
            "security_group_ids": ["sg-1"],
        }
        result = provider.diff("i-123", props, props)
        assert not result.changes
        assert not result.replaces

    def test_ami_change_triggers_replace(self, provider):
        old = {
            "ami_id": "ami-1",
            "key_name": "k",
            "user_data": "u",
            "root_block_device": {"volume_size": 50},
            "tags": {},
            "security_group_ids": [],
        }
        new = {**old, "ami_id": "ami-2"}
        result = provider.diff("i-123", old, new)
        assert "ami_id" in result.replaces

    def test_tag_change_is_update_not_replace(self, provider):
        old = {
            "ami_id": "ami-1",
            "key_name": "k",
            "user_data": "u",
            "root_block_device": {"volume_size": 50},
            "tags": {"a": "1"},
            "security_group_ids": [],
        }
        new = {**old, "tags": {"a": "2"}}
        result = provider.diff("i-123", old, new)
        assert result.changes
        assert not result.replaces

    def test_instance_types_change_ignored(self, provider):
        old = {
            "ami_id": "ami-1",
            "key_name": "k",
            "user_data": "u",
            "root_block_device": {"volume_size": 50},
            "tags": {},
            "security_group_ids": [],
            "instance_types": ["g6.xlarge"],
        }
        new = {**old, "instance_types": ["g5.xlarge", "g6.xlarge"]}
        result = provider.diff("i-123", old, new)
        assert not result.changes
        assert not result.replaces


class TestCapacityErrorCodes:
    def test_all_expected_codes_present(self):
        expected = {
            "InsufficientInstanceCapacity",
            "InstanceLimitExceeded",
            "Unsupported",
            "InsufficientFreeAddressesInSubnet",
        }
        assert CAPACITY_ERROR_CODES == expected
