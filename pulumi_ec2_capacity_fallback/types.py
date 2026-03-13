"""Type definitions for the Resilient EC2 component."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class BlockDeviceConfig:
    """Root block device configuration."""

    volume_size: int = 8
    volume_type: str = "gp3"
    encrypted: bool = True
    delete_on_termination: bool = True
    iops: Optional[int] = None
    throughput: Optional[int] = None


@dataclass
class ResilientInstanceArgs:
    """Arguments for creating a resilient EC2 instance.

    Args:
        instance_types: Ordered list of instance types to try. The first type
            is preferred; subsequent types are tried on capacity failure.
        subnet_ids: List of subnet IDs to try. The provider resolves the AZ
            for each subnet and tries combinations of (type, subnet) until
            one succeeds.
        ami_id: AMI ID to launch.
        security_group_ids: Security group IDs to attach.
        instance_profile_name: IAM instance profile name.
        key_name: SSH key pair name.
        root_block_device: Root block device configuration.
        user_data: User data script for instance initialization.
        tags: Tags to apply to the instance.
        az_suffixes: Restrict subnets to AZs ending with these suffixes.
            For example, ["a", "b"] only tries subnets in AZ A and B.
            Set to None to try all AZs.
        prefer_least_used_subnet: When True, selects the subnet with the
            most available IPs instead of trying all subnets.
    """

    instance_types: List[str]
    subnet_ids: List[str]
    ami_id: str
    security_group_ids: List[str]
    instance_profile_name: str = ""
    key_name: str = ""
    root_block_device: BlockDeviceConfig = field(default_factory=BlockDeviceConfig)
    user_data: str = ""
    tags: Dict[str, str] = field(default_factory=dict)
    az_suffixes: Optional[List[str]] = field(default_factory=lambda: ["a", "b"])
    prefer_least_used_subnet: bool = False
    iam_propagation_max_retries: int = 2
    iam_propagation_delay_seconds: int = 2
