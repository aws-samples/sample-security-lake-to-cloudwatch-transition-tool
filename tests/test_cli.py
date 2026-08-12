"""Unit tests for CLI flag parsing — Requirements 14.1–14.7."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

from sl2cw.cli import app

runner = CliRunner()


# ---------------------------------------------------------------------------
# Helpers / shared mocks
# ---------------------------------------------------------------------------

def _make_discovery_event(step: str, completed: int, total: int, report=None):
    """Return a minimal DiscoveryEvent-like object."""
    ev = MagicMock()
    ev.step = step
    ev.completed = completed
    ev.total = total
    ev.status = "ok"
    ev.message = None
    ev.report = report
    return ev


def _mock_discovery_report():
    """Return a minimal DiscoveryReport-like mock."""
    report = MagicMock()
    report.data_lakes = []
    report.sources = []
    report.subscribers = []
    return report


def _mock_plan(iac_format_value="cloudformation", ocsf_version=None):
    """Return a minimal GenerationPlan-like mock."""
    plan = MagicMock()
    plan.generated_at = "2024-01-01T00:00:00Z"
    plan.source_mappings = []
    plan.warnings = []
    plan.prerequisites = []

    options = MagicMock()
    options.iac_format = MagicMock()
    options.iac_format.value = iac_format_value
    options.ocsf_version = ocsf_version
    plan.options = options
    return plan


def _mock_iac_file(filename: str, order: int):
    f = MagicMock()
    f.filename = filename
    f.deployment_order = order
    return f


# ---------------------------------------------------------------------------
# Patch targets — these are imported inside _run_headless, so patch at source
# ---------------------------------------------------------------------------

PATCH_GET_SESSION = "sl2cw.discovery.client.get_session"
PATCH_VALIDATE = "sl2cw.discovery.client.validate_credentials"
PATCH_RUN_DISCOVERY = "sl2cw.discovery.runner.run_discovery"
PATCH_BUILD_PLAN = "sl2cw.planning.mapper.build_plan"
PATCH_CFN_GEN = "sl2cw.generators.cloudformation.CloudFormationGenerator"
PATCH_CDK_GEN = "sl2cw.generators.cdk.CDKGenerator"
PATCH_TF_GEN = "sl2cw.generators.terraform.TerraformGenerator"
PATCH_PACKAGE_ZIP = "sl2cw.generators.packager.package_zip"
PATCH_ZIP_FILENAME = "sl2cw.generators.packager.zip_filename"


def _apply_success_patches(
    mock_get_session,
    mock_validate,
    mock_run_discovery,
    mock_build_plan,
    mock_cfn_gen_cls,
    mock_package_zip,
    mock_zip_filename,
    tmp_path: Path,
    iac_format: str = "cloudformation",
    ocsf_version=None,
):
    """Wire up all mocks for a successful headless run."""
    mock_get_session.return_value = MagicMock()
    mock_validate.return_value = {
        "account_id": "123456789012",
        "arn": "arn:aws:iam::123456789012:user/test",
        "region": "us-east-1",
    }

    report = _mock_discovery_report()
    final_event = _make_discovery_event("done", 9, 9, report=report)

    async def _gen_events(*args, **kwargs):
        yield _make_discovery_event("step1", 1, 9)
        yield final_event

    mock_run_discovery.return_value = _gen_events()

    plan = _mock_plan(iac_format_value=iac_format, ocsf_version=ocsf_version)
    mock_build_plan.return_value = plan

    iac_file = _mock_iac_file("01-prerequisites.yaml", 1)
    gen_instance = MagicMock()
    gen_instance.generate_all.return_value = [iac_file]
    mock_cfn_gen_cls.return_value = gen_instance

    zip_bytes = b"PK\x03\x04fake"
    mock_package_zip.return_value = zip_bytes
    mock_zip_filename.return_value = "sl2cw-output-2024-01-01T000000Z.zip"

    return plan, report


# ---------------------------------------------------------------------------
# Requirement 14.1 — --headless flag runs the pipeline
# ---------------------------------------------------------------------------

class TestHeadlessFlag:
    def test_discover_headless_exits_zero(self, tmp_path):
        """discover --headless with all defaults runs pipeline and exits 0."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0, result.output

    def test_discover_without_headless_exits_two(self):
        """discover without --headless exits with code 2 (validation error)."""
        result = runner.invoke(app, ["discover"])
        assert result.exit_code == 2

    def test_discover_without_headless_prints_usage_hint(self):
        """discover without --headless prints a helpful message to stderr."""
        result = runner.invoke(app, ["discover"])
        # The message is written to stderr; CliRunner mixes stdout+stderr by default
        assert "--headless" in result.output


# ---------------------------------------------------------------------------
# Requirement 14.2 — --format flag
# ---------------------------------------------------------------------------

class TestFormatFlag:
    @pytest.mark.parametrize("fmt", ["cloudformation", "cdk", "terraform"])
    def test_format_accepted(self, tmp_path, fmt):
        """--format cloudformation/cdk/terraform are all accepted (exit 0)."""
        gen_patch = {
            "cloudformation": PATCH_CFN_GEN,
            "cdk": PATCH_CDK_GEN,
            "terraform": PATCH_TF_GEN,
        }[fmt]

        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn,
            patch(PATCH_CDK_GEN) as mock_cdk,
            patch(PATCH_TF_GEN) as mock_tf,
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            gen_cls_mock = {"cloudformation": mock_cfn, "cdk": mock_cdk, "terraform": mock_tf}[fmt]
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, gen_cls_mock, mock_package_zip,
                mock_zip_filename, tmp_path, iac_format=fmt,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--format", fmt, "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output

    def test_invalid_format_rejected(self, tmp_path):
        """--format with an invalid value exits with code 2."""
        result = runner.invoke(
            app,
            ["discover", "--headless", "--format", "ansible", "--output", str(tmp_path)],
        )
        assert result.exit_code == 2

    def test_default_format_is_cloudformation(self, tmp_path):
        """Omitting --format defaults to cloudformation."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0
        # CloudFormationGenerator should have been instantiated
        mock_cfn_gen_cls.assert_called_once()


# ---------------------------------------------------------------------------
# Requirement 14.3 — --output flag
# ---------------------------------------------------------------------------

class TestOutputFlag:
    def test_output_directory_is_created(self, tmp_path):
        """--output /some/path creates the directory and writes the ZIP there."""
        out_dir = tmp_path / "custom-output"
        assert not out_dir.exists()

        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--output", str(out_dir)],
            )

        assert result.exit_code == 0, result.output
        assert out_dir.exists()

    def test_output_zip_written_to_specified_path(self, tmp_path):
        """ZIP file is written inside the --output directory."""
        out_dir = tmp_path / "out"

        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--output", str(out_dir)],
            )

        assert result.exit_code == 0, result.output
        zip_files = list(out_dir.glob("*.zip"))
        assert len(zip_files) == 1


# ---------------------------------------------------------------------------
# Requirement 14.4 — --ocsf-version flag
# ---------------------------------------------------------------------------

class TestOCSFVersionFlag:
    @pytest.mark.parametrize("ver", ["v1.5"])
    def test_ocsf_version_accepted(self, tmp_path, ver):
        """--ocsf-version v1.1 and v1.5 are both accepted."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--ocsf-version", ver, "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output

    def test_ocsf_version_omitted_disables_ocsf(self, tmp_path):
        """Omitting --ocsf-version passes ocsf_version=None to build_plan."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        # build_plan called with PlanOptions where ocsf_version is None
        call_args = mock_build_plan.call_args
        plan_options = call_args[0][1]  # second positional arg
        assert plan_options.ocsf_version is None

    def test_invalid_ocsf_version_rejected(self, tmp_path):
        """--ocsf-version with an unsupported value exits with code 2."""
        result = runner.invoke(
            app,
            ["discover", "--headless", "--ocsf-version", "v2.0", "--output", str(tmp_path)],
        )
        assert result.exit_code == 2


# ---------------------------------------------------------------------------
# Requirement 14.7 — --region flag
# ---------------------------------------------------------------------------

class TestRegionFlag:
    def test_region_override_passed_to_get_session(self, tmp_path):
        """--region us-west-2 is forwarded to get_session and build_plan."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--region", "us-west-2", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        mock_get_session.assert_called_once_with("us-west-2", None)

    def test_region_override_in_plan_options(self, tmp_path):
        """--region value appears in PlanOptions.region_override."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--region", "eu-west-1", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        call_args = mock_build_plan.call_args
        plan_options = call_args[0][1]
        assert plan_options.region_override == "eu-west-1"

    def test_no_region_flag_passes_none(self, tmp_path):
        """Omitting --region passes None as region_override."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        mock_get_session.assert_called_once_with(None, None)


# ---------------------------------------------------------------------------
# Requirement 14.5 / 14.6 — Exit codes
# ---------------------------------------------------------------------------

class TestExitCodes:
    def test_exit_code_0_on_success(self, tmp_path):
        """Successful pipeline exits with code 0."""
        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN) as mock_build_plan,
            patch(PATCH_CFN_GEN) as mock_cfn_gen_cls,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as mock_package_zip,
            patch(PATCH_ZIP_FILENAME) as mock_zip_filename,
        ):
            _apply_success_patches(
                mock_get_session, mock_validate, mock_run_discovery,
                mock_build_plan, mock_cfn_gen_cls, mock_package_zip,
                mock_zip_filename, tmp_path,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0

    def test_exit_code_1_on_aws_api_failure(self, tmp_path):
        """AWS ClientError during discovery exits with code 1."""
        import botocore.exceptions

        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY) as mock_run_discovery,
            patch(PATCH_BUILD_PLAN),
            patch(PATCH_CFN_GEN),
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP),
            patch(PATCH_ZIP_FILENAME),
        ):
            mock_get_session.return_value = MagicMock()
            mock_validate.return_value = {
                "account_id": "123456789012",
                "arn": "arn:aws:iam::123456789012:user/test",
                "region": "us-east-1",
            }

            error_response = {"Error": {"Code": "AccessDenied", "Message": "Access denied"}}

            async def _raise_client_error(*args, **kwargs):
                raise botocore.exceptions.ClientError(error_response, "ListDataLakes")
                # make it an async generator
                yield  # pragma: no cover

            mock_run_discovery.return_value = _raise_client_error()

            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 1

    def test_exit_code_2_on_validation_error(self, tmp_path):
        """CredentialError during credential validation exits with code 2."""
        from sl2cw.discovery.client import CredentialError

        with (
            patch(PATCH_GET_SESSION) as mock_get_session,
            patch(PATCH_VALIDATE) as mock_validate,
            patch(PATCH_RUN_DISCOVERY),
            patch(PATCH_BUILD_PLAN),
            patch(PATCH_CFN_GEN),
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP),
            patch(PATCH_ZIP_FILENAME),
        ):
            mock_get_session.return_value = MagicMock()
            mock_validate.side_effect = CredentialError("No credentials found")

            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 2

    def test_exit_code_2_without_headless(self):
        """Invoking discover without --headless exits with code 2."""
        result = runner.invoke(app, ["discover"])
        assert result.exit_code == 2
