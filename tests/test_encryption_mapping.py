"""Property test for encryption mapping correctness.

Validates: Requirements 6.1, 6.2, 6.3
Property 6: Encryption Mapping Correctness
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.discovery.models import EncryptionConfig, EncryptionType
from sl2cw.planning.mapper import map_encryption


@given(
    st.builds(
        EncryptionConfig,
        type=st.sampled_from(EncryptionType),
        kms_key_arn=st.one_of(st.none(), st.text(min_size=1, max_size=100)),
    )
)
@settings(max_examples=100)
def test_encryption_mapping_correctness(encryption: EncryptionConfig) -> None:
    """Property 6: Encryption Mapping Correctness.

    Validates: Requirements 6.1, 6.2, 6.3
    """
    result = map_encryption(encryption)

    if encryption.type == EncryptionType.S3_MANAGED_KEY:
        assert result.target_type == "AES256"
        assert result.logs_managed_tag == False
    elif encryption.type == EncryptionType.SSE_KMS and encryption.kms_key_arn is not None:
        assert result.target_type == "KMS"
        assert result.logs_managed_tag == True
        assert result.target_kms_arn == encryption.kms_key_arn
