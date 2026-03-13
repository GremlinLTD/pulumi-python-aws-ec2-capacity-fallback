# pulumi-aws-ec2-capacity-fallback

A Pulumi dynamic resource provider that launches EC2 instances with automatic capacity fallback. You provide an ordered list of instance types and subnets, and the component walks through each type/AZ combination until one launches successfully. If AWS returns `InsufficientInstanceCapacity` or similar errors, it moves on to the next option without failing the deployment.

Built for GPU instance types (g6, g5, p5, etc.) where capacity is limited and unevenly distributed across availability zones, but works with any instance type.

Once an instance is running, the component locks the launched type and subnet. Changing your type preferences in config won't replace an existing instance -- use `pulumi up --replace <urn>` for that.

The component pre-filters combinations using `describe_instance_type_offerings` before attempting any launches, supports AZ suffix filtering, optional least-used subnet selection, and in-place updates for tags and security groups.

## Installation

Install directly from GitHub:

```bash
uv add git+ssh://git@github.com/GremlinLTD/pulumi-python-aws-ec2-capacity-fallback.git
```

Or with pip:

```bash
pip install git+ssh://git@github.com/GremlinLTD/pulumi-python-aws-ec2-capacity-fallback.git
```

To pin a specific version tag:

```bash
uv add git+ssh://git@github.com/GremlinLTD/pulumi-python-aws-ec2-capacity-fallback.git@v0.1.0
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
| `iam_propagation_max_retries` | `int` | `2` | Retry count for IAM instance profile propagation delays |
| `iam_propagation_delay_seconds` | `int` | `2` | Seconds to wait between IAM propagation retries |

## Outputs

| Name | Type | Description |
|------|------|-------------|
| `instance_id` | `str` | AWS EC2 instance ID |
| `private_ip` | `str` | Private IP address |
| `public_ip` | `str` | Public IP address (if applicable) |
| `availability_zone` | `str` | AZ where the instance was launched |
| `launched_instance_type` | `str` | The actual instance type that was launched |
| `launched_subnet_id` | `str` | The actual subnet used |

## Re-runs

Running `pulumi up` again is safe. The diff logic works like this:

- Instance type/subnet/AZ preference changes in config are ignored. The existing instance keeps whatever it launched with.
- Tag and security group changes are applied in-place, no replacement.
- AMI, volume size, key name, or user data changes trigger replacement (delete + create with fallback).
- To force a type change on an existing instance, use `pulumi up --replace <urn>`.

## Retryable errors

The following AWS errors trigger fallback to the next type/AZ combination:

- `InsufficientInstanceCapacity` -- no capacity for this type in this AZ
- `InstanceLimitExceeded` -- account limit reached for this type
- `Unsupported` -- instance type not supported in this AZ
- `InsufficientFreeAddressesInSubnet` -- subnet has no available IPs

Any other error (e.g. `UnauthorizedOperation`) is raised immediately.
