"""Basic example: launch a GPU instance with capacity fallback."""

import pulumi
import pulumi_aws as aws

from pulumi_ec2_capacity_fallback import (
    ResilientInstance,
    ResilientInstanceArgs,
    BlockDeviceConfig,
)

# Look up the latest Ubuntu 24.04 AMI
ami = aws.ec2.get_ami(
    most_recent=True,
    owners=["099720109477"],
    filters=[
        {
            "name": "name",
            "values": ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"],
        }
    ],
)

# Create a GPU instance with fallback types
gpu_instance = ResilientInstance(
    "my-gpu-node",
    args=ResilientInstanceArgs(
        # Types are tried in order. If g6.xlarge has no capacity,
        # g6e.xlarge is tried, then g5.xlarge, etc.
        instance_types=["g6.xlarge", "g6e.xlarge", "g5.xlarge"],
        subnet_ids=["subnet-abc123", "subnet-def456"],
        ami_id=ami.id,
        security_group_ids=["sg-abc123"],
        instance_profile_name="my-instance-profile",
        key_name="my-ssh-key",
        root_block_device=BlockDeviceConfig(
            volume_size=100,
            volume_type="gp3",
            encrypted=True,
        ),
        tags={
            "Name": "my-gpu-node",
            "Environment": "dev",
        },
        # Only try AZs ending in 'a' or 'b' (default)
        az_suffixes=["a", "b"],
    ),
    region="us-east-1",
)

pulumi.export("instance_id", gpu_instance.instance_id)
pulumi.export("private_ip", gpu_instance.private_ip)
pulumi.export("launched_type", gpu_instance.launched_instance_type)
pulumi.export("availability_zone", gpu_instance.availability_zone)
