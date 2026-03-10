# pulumi-aws-ec2-capacity-fallback

A Pulumi component that launches EC2 instances with automatic fallback across instance types and availability zones when AWS returns capacity errors.

## The problem

When launching GPU instances (g6, g5, p5, etc.), AWS frequently returns `InsufficientInstanceCapacity` because GPU capacity is limited and unevenly distributed across AZs. This causes `pulumi up` to fail, requiring manual intervention to try a different instance type or AZ.

## The solution

This component wraps EC2 instance creation with retry logic. You provide an ordered list of instance types, and the component:

1. Checks `describe_instance_type_offerings` to skip types not offered in the target AZs
2. Attempts to launch each remaining type/AZ combination via `run_instances`
3. On `InsufficientInstanceCapacity`, `Unsupported`, or `InstanceLimitExceeded`, automatically tries the next combination
4. Once launched, the instance type is locked -- subsequent `pulumi up` runs will not replace the instance even if a different type is now preferred

## Features

- Automatic fallback across multiple instance types in priority order
- Automatic fallback across multiple availability zones
- Pre-flight offerings check to skip types not available in target AZs
- AZ filtering (e.g. restrict to AZ A and B only)
- Least-used subnet selection for balanced distribution
- In-place tag and security group updates without instance replacement
- Instance type locked after creation (use `pulumi up --replace <urn>` to force change)

## Installation

```bash
uv add pulumi-aws-ec2-capacity-fallback
```

Or with pip:

```bash
pip install pulumi-aws-ec2-capacity-fallback
```

## Usage

### Typed API (recommended)

```python
from pulumi_ec2_capacity_fallback import (
    ResilientInstance,
    ResilientInstanceArgs,
    BlockDeviceConfig,
)

instance = ResilientInstance(
    "my-gpu-node",
    args=ResilientInstanceArgs(
        instance_types=["g6.xlarge", "g6e.xlarge", "g5.xlarge"],
        subnet_ids=["subnet-abc123", "subnet-def456"],
        ami_id="ami-0123456789abcdef0",
        security_group_ids=["sg-abc123"],
        instance_profile_name="my-profile",
        key_name="my-key",
        root_block_device=BlockDeviceConfig(volume_size=100),
        tags={"Name": "my-gpu-node"},
    ),
    region="us-east-1",
)
```

### Raw API (for Pulumi Output inputs)

When your inputs are Pulumi Outputs (e.g. subnet IDs from another resource), use `ResilientInstanceRaw`:

```python
from pulumi_ec2_capacity_fallback import ResilientInstanceRaw

instance = ResilientInstanceRaw(
    "my-node",
    props={
        "instance_types": ["g6.xlarge", "g5.xlarge"],
        "subnet_ids": vpc_component.private_subnet_ids,  # Output[List[str]]
        "ami_id": ami.id,                                 # Output[str]
        "security_group_ids": [sg.id],
        "instance_profile_name": profile.name,
        "key_name": "my-key",
        "root_block_device": {
            "volume_size": 100,
            "volume_type": "gp3",
            "encrypted": True,
            "delete_on_termination": True,
        },
        "tags": {"Name": "my-node"},
        "region": "us-east-1",
    },
)
```

## Inputs

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `instance_types` | `List[str]` | required | Ordered list of instance types to try (primary first) |
| `subnet_ids` | `List[str]` | required | Subnet IDs to try across AZs |
| `ami_id` | `str` | required | AMI ID to launch |
| `security_group_ids` | `List[str]` | required | Security group IDs to attach |
| `instance_profile_name` | `str` | `""` | IAM instance profile name |
| `key_name` | `str` | `""` | SSH key pair name |
| `root_block_device` | `BlockDeviceConfig` | 8GB gp3 | Root volume configuration |
| `user_data` | `str` | `""` | User data script |
| `tags` | `Dict[str, str]` | `{}` | Tags for the instance |
| `az_suffixes` | `List[str]` | `["a", "b"]` | Restrict to AZs ending with these suffixes. Set to `None` for all AZs |
| `prefer_least_used_subnet` | `bool` | `False` | Pick the subnet with the most available IPs |

## Outputs

| Name | Type | Description |
|------|------|-------------|
| `instance_id` | `str` | AWS EC2 instance ID |
| `private_ip` | `str` | Private IP address |
| `public_ip` | `str` | Public IP address (if applicable) |
| `availability_zone` | `str` | AZ where the instance was launched |
| `launched_instance_type` | `str` | The actual instance type that was launched |
| `launched_subnet_id` | `str` | The actual subnet used |

## How it handles re-runs

The component is designed to be safe on subsequent `pulumi up` runs:

- **Instance type changes in config**: ignored. The existing instance keeps its launched type.
- **Subnet/AZ changes in config**: ignored. The existing instance stays in its launched subnet.
- **Tag changes**: applied in-place (no instance replacement).
- **Security group changes**: applied in-place.
- **AMI changes**: triggers instance replacement (delete + create with fallback).
- **Volume size changes**: triggers instance replacement.
- **Intentional type change**: use `pulumi up --replace <urn>` to force recreation.

## Retryable errors

The following AWS errors trigger fallback to the next type/AZ combination:

- `InsufficientInstanceCapacity` -- no capacity for this type in this AZ
- `InstanceLimitExceeded` -- account limit reached for this type
- `Unsupported` -- instance type not supported in this AZ
- `InsufficientFreeAddressesInSubnet` -- subnet has no available IPs

Any other error (e.g. `UnauthorizedOperation`) is raised immediately.
