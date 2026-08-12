"""Integration tests for headless CLI end-to-end — Requirements 14.1–14.6."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from sl2cw.cli import app

runner = CliRunner()

# ---------------------------------------------------------------------------
# Patch targets (same as test_cli.py — patched at source module)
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

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_event(step: str, completed: int, total: int, report=None):
    ev = MagicMock()
    ev.step = step
    ev.completed = completed
    ev.total = total
    ev.status = "ok"
    ev.message = None
    ev.report = report
    return ev


def _make_discovery_report():
    report = MagicMock()
    report.data_lakes = []
    report.sources = []
    report.subscribers = []
    return report


def _make_plan(iac_format_value: str = "cloudformation", ocsf_version=None):
    plan = MagicMock()
    plan.generated_at = "2024-06-01T12:00:00+00:00"
    plan.source_mappings = []
    plan.warnings = []
    plan.prerequisites = []

    options = MagicMock()
    options.iac_format = MagicMock()
    options.iac_format.value = iac_format_value
    options.ocsf_version = ocsf_version
    plan.options = options
    return plan


def _make_iac_file(filename: str, order: int):
    f = MagicMock()
    f.filename = filename
    f.deployment_order = order
    return f


def _real_zip_bytes() -> bytes:
    """Return a minimal but valid ZIP archive as bytes."""
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.md", "# sl2cw Output Package\n")
        zf.writestr("discovery-report.json", "{}")
        zf.writestr("plan.json", "{}")
        zf.writestr("01-prerequisites.yaml", "# placeholder\n")
    return buf.getvalue()


def _wire_success_mocks(
    mock_get_session,
    mock_validate,
    mock_run_discovery,
    mock_build_plan,
    mock_gen_cls,
    mock_package_zip,
    mock_zip_filename,
    iac_format: str = "cloudformation",
    ocsf_version=None,
    zip_fname: str = "sl2cw-output-2024-06-01T12-00-00+00-00.zip",
    iac_filename: str = "01-prerequisites.yaml",
):
    mock_get_session.return_value = MagicMock()
    mock_validate.return_value = {
        "account_id": "123456789012",
        "arn": "arn:aws:iam::123456789012:user/test",
        "region": "us-east-1",
    }

    report = _make_discovery_report()
    final_event = _make_event("done", 9, 9, report=report)

    async def _gen_events(*args, **kwargs):
        yield _make_event("step1", 1, 9)
        yield final_event

    mock_run_discovery.return_value = _gen_events()

    plan = _make_plan(iac_format_value=iac_format, ocsf_version=ocsf_version)
    mock_build_plan.return_value = plan

    iac_file = _make_iac_file(iac_filename, 1)
    gen_instance = MagicMock()
    gen_instance.generate_all.return_value = [iac_file]
    mock_gen_cls.return_value = gen_instance

    mock_package_zip.return_value = _real_zip_bytes()
    mock_zip_filename.return_value = zip_fname

    return plan, report


# ---------------------------------------------------------------------------
# Core end-to-end assertions (Requirement 14.1, 14.3, 14.5)
# ---------------------------------------------------------------------------

class TestHeadlessCLIEndToEnd:
    """Invoke CLI with --headless and verify ZIP written to --output."""

    def test_exit_code_is_zero(self, tmp_path):
        """Requirement 14.5: successful run exits with code 0."""
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname)
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0, result.output

    def test_zip_file_exists_in_output_directory(self, tmp_path):
        """Requirement 14.3: a ZIP file is written inside the --output directory."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                zip_fname=zip_fname,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0, result.output
        zip_files = list(tmp_path.glob("*.zip"))
        assert len(zip_files) == 1, f"Expected 1 ZIP file, found: {zip_files}"

    def test_zip_filename_matches_pattern(self, tmp_path):
        """Requirement 14.3: ZIP filename matches sl2cw-output-*.zip pattern."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                zip_fname=zip_fname,
            )
            runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        zip_files = list(tmp_path.glob("*.zip"))
        assert len(zip_files) == 1
        pattern = re.compile(r"^sl2cw-output-.+\.zip$")
        assert pattern.match(zip_files[0].name), (
            f"ZIP filename '{zip_files[0].name}' does not match sl2cw-output-*.zip"
        )

    def test_zip_contains_valid_zip_bytes(self, tmp_path):
        """Requirement 14.3: the written file is a valid ZIP archive."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                zip_fname=zip_fname,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0, result.output
        zip_files = list(tmp_path.glob("*.zip"))
        assert len(zip_files) == 1
        assert zipfile.is_zipfile(zip_files[0]), "Written file is not a valid ZIP archive"

    def test_stdout_contains_summary(self, tmp_path):
        """Requirement 14.5: stdout contains a summary mentioning generated files."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                zip_fname=zip_fname,
            )
            result = runner.invoke(app, ["discover", "--headless", "--output", str(tmp_path)])

        assert result.exit_code == 0, result.output
        # The summary block is printed by _print_summary
        assert "sl2cw Output Package Summary" in result.output
        assert zip_fname in result.output


# ---------------------------------------------------------------------------
# Format-specific filename assertions (Requirement 14.2)
# ---------------------------------------------------------------------------

class TestFormatFilenamesInSummary:
    """--format cdk and --format terraform produce .ts and .tf filenames in summary."""

    def test_cdk_format_shows_ts_filename_in_summary(self, tmp_path):
        """--format cdk: summary output mentions a .ts file."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN),
            patch(PATCH_CDK_GEN) as m_gen,
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                iac_format="cdk",
                zip_fname=zip_fname,
                iac_filename="01-prerequisites.ts",
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--format", "cdk", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        assert ".ts" in result.output, "Expected .ts filename in summary for CDK format"

    def test_terraform_format_shows_tf_filename_in_summary(self, tmp_path):
        """--format terraform: summary output mentions a .tf file."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN),
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN) as m_gen,
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                iac_format="terraform",
                zip_fname=zip_fname,
                iac_filename="01-prerequisites.tf",
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--format", "terraform", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        assert ".tf" in result.output, "Expected .tf filename in summary for Terraform format"


# ---------------------------------------------------------------------------
# OCSF version in summary (Requirement 14.4)
# ---------------------------------------------------------------------------

class TestOCSFVersionInSummary:
    """--ocsf-version is reflected in the summary output."""

    @pytest.mark.parametrize("ver,expected", [("v1.5", "v1.5")])
    def test_ocsf_version_appears_in_summary(self, tmp_path, ver, expected):
        """Requirement 14.4: OCSF version flag value appears in stdout summary."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"

        # Build an ocsf_version mock that has .value == ver
        ocsf_mock = MagicMock()
        ocsf_mock.value = ver

        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                ocsf_version=ocsf_mock,
                zip_fname=zip_fname,
            )
            result = runner.invoke(
                app,
                [
                    "discover", "--headless",
                    "--ocsf-version", ver,
                    "--output", str(tmp_path),
                ],
            )

        assert result.exit_code == 0, result.output
        assert expected in result.output, (
            f"Expected OCSF version '{expected}' in summary output.\nOutput:\n{result.output}"
        )

    def test_ocsf_disabled_shows_disabled_in_summary(self, tmp_path):
        """Omitting --ocsf-version shows 'disabled' in the summary."""
        zip_fname = "sl2cw-output-2024-06-01T12-00-00+00-00.zip"
        with (
            patch(PATCH_GET_SESSION) as m_sess,
            patch(PATCH_VALIDATE) as m_val,
            patch(PATCH_RUN_DISCOVERY) as m_disc,
            patch(PATCH_BUILD_PLAN) as m_plan,
            patch(PATCH_CFN_GEN) as m_gen,
            patch(PATCH_CDK_GEN),
            patch(PATCH_TF_GEN),
            patch(PATCH_PACKAGE_ZIP) as m_zip,
            patch(PATCH_ZIP_FILENAME) as m_fname,
        ):
            _wire_success_mocks(
                m_sess, m_val, m_disc, m_plan, m_gen, m_zip, m_fname,
                ocsf_version=None,
                zip_fname=zip_fname,
            )
            result = runner.invoke(
                app,
                ["discover", "--headless", "--output", str(tmp_path)],
            )

        assert result.exit_code == 0, result.output
        assert "disabled" in result.output, (
            f"Expected 'disabled' in summary when --ocsf-version is omitted.\nOutput:\n{result.output}"
        )
