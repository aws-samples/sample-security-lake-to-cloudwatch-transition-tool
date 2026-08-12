"""AWS regions that support CloudWatch Logs cross-account centralization."""

# All commercial AWS regions that support CloudWatch Logs cross-account
# observability via Observability Access Manager (OAM).
# Source: https://docs.aws.amazon.com/general/latest/gr/cloudwatchoam.html
CW_CENTRALIZATION_REGIONS: list[str] = [
    # US
    "us-east-1",       # US East (N. Virginia)
    "us-east-2",       # US East (Ohio)
    "us-west-1",       # US West (N. California)
    "us-west-2",       # US West (Oregon)
    # Africa
    "af-south-1",      # Africa (Cape Town)
    # Asia Pacific
    "ap-east-1",       # Asia Pacific (Hong Kong)
    "ap-east-2",       # Asia Pacific (Taipei)
    "ap-south-1",      # Asia Pacific (Mumbai)
    "ap-south-2",      # Asia Pacific (Hyderabad)
    "ap-northeast-1",  # Asia Pacific (Tokyo)
    "ap-northeast-2",  # Asia Pacific (Seoul)
    "ap-northeast-3",  # Asia Pacific (Osaka)
    "ap-southeast-1",  # Asia Pacific (Singapore)
    "ap-southeast-2",  # Asia Pacific (Sydney)
    "ap-southeast-3",  # Asia Pacific (Jakarta)
    "ap-southeast-4",  # Asia Pacific (Melbourne)
    "ap-southeast-5",  # Asia Pacific (Malaysia)
    "ap-southeast-6",  # Asia Pacific (New Zealand)
    "ap-southeast-7",  # Asia Pacific (Thailand)
    # Canada
    "ca-central-1",    # Canada (Central)
    "ca-west-1",       # Canada West (Calgary)
    # Europe
    "eu-central-1",    # Europe (Frankfurt)
    "eu-central-2",    # Europe (Zurich)
    "eu-north-1",      # Europe (Stockholm)
    "eu-south-1",      # Europe (Milan)
    "eu-south-2",      # Europe (Spain)
    "eu-west-1",       # Europe (Ireland)
    "eu-west-2",       # Europe (London)
    "eu-west-3",       # Europe (Paris)
    # Israel
    "il-central-1",    # Israel (Tel Aviv)
    # Mexico
    "mx-central-1",    # Mexico (Central)
    # Middle East
    "me-central-1",    # Middle East (UAE)
    "me-south-1",      # Middle East (Bahrain)
    # South America
    "sa-east-1",       # South America (São Paulo)
]
