"""FastAPI server — app definition and route registration."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import secrets
import time
from typing import AsyncGenerator, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from sl2cw.discovery.client import CredentialError, get_session, validate_credentials
from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import run_discovery
from sl2cw.generators.cdk import CDKGenerator
from sl2cw.generators.cloudformation import CloudFormationGenerator
from sl2cw.generators.packager import package_zip, zip_filename
from sl2cw.generators.terraform import TerraformGenerator
from sl2cw.planning.mapper import build_plan
from sl2cw.planning.models import IaCFile, IaCFormat, GenerationPlan, PlanOptions

logger = logging.getLogger("sl2cw")

# ---------------------------------------------------------------------------
# M-3 / M-4: Per-session CSRF token
# ---------------------------------------------------------------------------

_session_token: str = secrets.token_urlsafe(32)

# ---------------------------------------------------------------------------
# M-9: Idle timeout for _state
# ---------------------------------------------------------------------------

_STATE_IDLE_TIMEOUT = 300  # 5 minutes

# ---------------------------------------------------------------------------
# M-6: Allowed telemetry_config keys
# ---------------------------------------------------------------------------

_ALLOWED_TELEMETRY_CONFIG_KEYS: set[str] = {
    "service",
    "enable_flow_logs",
    "enable_query_logging",
    "enable_management_events",
    "enable_data_events",
    "enable_audit_logs",
    "enable_logging",
    "enable_findings_export",
    "enable_access_logs",
    "read_write_type",
    "resource_type",
    "use_service_linked_channel",
    "traffic_type",
}

# ---------------------------------------------------------------------------
# PlanningError — raised by planning/generator code, mapped to HTTP 500
# ---------------------------------------------------------------------------


class PlanningError(Exception):
    """Raised when plan or IaC generation fails with a descriptive message."""


# ---------------------------------------------------------------------------
# Request body models
# ---------------------------------------------------------------------------


class PlanRequest(BaseModel):
    options: PlanOptions
    report: DiscoveryReport


class AutoAddRequest(BaseModel):
    dry_run: bool = False


class DataSourceUpdate(BaseModel):
    display_name: Optional[str] = None
    resource_type: Optional[str] = None
    telemetry_type: Optional[str] = None
    telemetry_source_types: Optional[list[str]] = None
    log_group_pattern: Optional[str] = None
    telemetry_config: Optional[dict] = None


# ---------------------------------------------------------------------------
# In-memory session state — holds the most recent plan, discovery report,
# and generated IaC files so GET /api/export can assemble the ZIP.
# ---------------------------------------------------------------------------

_state: dict = {
    "discovery_report": None,   # DiscoveryReport | None
    "generation_plan": None,     # GenerationPlan | None
    "iac_files": None,          # list[IaCFile] | None
    "profile": None,            # str | None — AWS named profile
}

# M-9: Track last access time
_state_last_accessed: float = time.time()


def _touch_state() -> None:
    """Update the last-accessed timestamp for _state."""
    global _state_last_accessed
    _state_last_accessed = time.time()


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class ValidateCredentialsRequest(BaseModel):
    region_override: Optional[str] = None
    profile: Optional[str] = None


class ValidateCredentialsResponse(BaseModel):
    account_id: str
    arn: str
    region: str
    delegated_admin_warning: Optional[str] = None


class IaCFileMetadata(BaseModel):
    """IaCFile metadata returned by POST /api/generate — content omitted for preview."""

    filename: str
    deployment_order: int


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

_WEB_DIST = pathlib.Path(__file__).parent / "web" / "dist"


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    from fastapi.middleware.cors import CORSMiddleware
    from starlette.middleware.base import BaseHTTPMiddleware

    app = FastAPI(title="sl2cw", docs_url="/api/docs", redoc_url=None)

    # Reject requests whose Host header is not a loopback name. The server only binds
    # to localhost, but without this check a DNS rebinding attack from a web page
    # could still read the session token and drive the API with the user's AWS
    # credentials. "testserver" is the host name used by FastAPI's TestClient.
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"],
    )

    # M-3: Dynamic CORS origins based on the port being used
    _port = os.environ.get("_SL2CW_INTERNAL_PORT", "3000")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            f"http://localhost:{_port}",
            f"http://127.0.0.1:{_port}",
        ],
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "X-SL2CW-Token"],
    )

    # M-3 / M-4: CSRF token verification middleware
    # The token protects against cross-site request forgery. ALL state-changing
    # or sensitive requests must include the token (via X-SL2CW-Token header or
    # ?token= query parameter for GET endpoints like SSE/downloads).
    class CSRFMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            # Skip CSRF check for health and session-token endpoints
            if request.url.path in ("/api/health", "/api/session-token"):
                response = await call_next(request)
                return response

            # Skip for test clients (FastAPI TestClient uses "testclient" as host)
            client_host = request.client.host if request.client else ""
            if client_host == "testclient":
                response = await call_next(request)
                return response

            # For non-safe methods (POST, PUT, DELETE), always require token
            # For GET endpoints that are state-sensitive (/api/discover, /api/export),
            # also require token (passed as query param since EventSource/downloads
            # cannot set custom headers)
            needs_csrf = request.method not in ("GET", "HEAD", "OPTIONS")
            if not needs_csrf and request.url.path in ("/api/discover", "/api/export"):
                needs_csrf = True

            if needs_csrf:
                # Accept token from header or query parameter
                token = (
                    request.headers.get("X-SL2CW-Token")
                    or request.query_params.get("token")
                )
                if token != _session_token:
                    return JSONResponse(
                        status_code=403,
                        content={"error": "Missing or invalid session token"},
                    )

            response = await call_next(request)
            return response

    app.add_middleware(CSRFMiddleware)

    # ------------------------------------------------------------------
    # M-5: Generic 500 handler for unhandled exceptions
    # ------------------------------------------------------------------

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": "Internal server error"},
        )

    # ------------------------------------------------------------------
    # Background check for stale mappings on startup
    # ------------------------------------------------------------------

    @app.on_event("startup")
    async def _check_mapping_freshness() -> None:
        """Non-blocking check against AWS docs for new data sources."""
        # M-10: Skip if opt-out env var is set
        if os.environ.get("_SL2CW_NO_CHECK_UPDATES"):
            return

        async def _check() -> None:
            await asyncio.sleep(2)  # let the server finish starting
            try:
                from sl2cw.utils.check_updates import check_for_updates
                result = await asyncio.to_thread(check_for_updates, timeout=10)
                if result.success and not result.is_current:
                    new_items = result.new_data_sources + result.new_resource_types
                    logger.warning(
                        "sl2cw: New data sources found in AWS docs not yet supported by this tool: %s. "
                        "Run 'sl2cw check-updates' for details.",
                        ", ".join(new_items[:5]),
                    )
            except Exception as exc:
                logger.debug("Startup mapping check failed: %s", exc)

        asyncio.create_task(_check())

    # ------------------------------------------------------------------
    # M-9: Background task to clear idle state
    # ------------------------------------------------------------------

    @app.on_event("startup")
    async def _start_idle_state_cleaner() -> None:
        """Background task that clears _state if idle for more than _STATE_IDLE_TIMEOUT."""

        async def _idle_cleaner() -> None:
            while True:
                await asyncio.sleep(60)
                elapsed = time.time() - _state_last_accessed
                if elapsed > _STATE_IDLE_TIMEOUT:
                    if any(_state.get(k) is not None for k in ("discovery_report", "generation_plan", "iac_files", "profile")):
                        _state["discovery_report"] = None
                        _state["generation_plan"] = None
                        _state["iac_files"] = None
                        _state["profile"] = None
                        logger.info("Cleared _state after %.0f seconds of inactivity.", elapsed)

        asyncio.create_task(_idle_cleaner())

    # ------------------------------------------------------------------
    # Exception handlers
    # ------------------------------------------------------------------

    @app.exception_handler(CredentialError)
    async def credential_error_handler(request: Request, exc: CredentialError) -> JSONResponse:
        # CredentialError contains user-facing auth failure messages (no stack traces)
        return JSONResponse(status_code=401, content={"error": str(exc)})

    @app.exception_handler(PlanningError)
    async def planning_error_handler(request: Request, exc: PlanningError) -> JSONResponse:
        # PlanningError contains user-facing messages from our own code (not stack traces)
        logger.error("Planning error: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})

    # ------------------------------------------------------------------
    # M-3 / M-4: GET /api/session-token — return the CSRF token
    # ------------------------------------------------------------------

    @app.get("/api/session-token")
    async def get_session_token(request: Request) -> dict:
        """Return the session token for CSRF protection.

        Accessible only from allowed CORS origins (the frontend fetches this
        on page load). The CORS middleware blocks cross-origin reads, so a
        malicious page cannot obtain this token.
        """
        return {"token": _session_token}

    # ------------------------------------------------------------------
    # POST /api/validate-credentials
    # ------------------------------------------------------------------

    @app.post("/api/validate-credentials", response_model=ValidateCredentialsResponse)
    async def validate_credentials_endpoint(
        body: ValidateCredentialsRequest = ValidateCredentialsRequest(),
    ) -> ValidateCredentialsResponse:
        """Validate AWS credentials and return caller identity."""
        _touch_state()
        session = get_session(body.region_override, body.profile)
        _state["profile"] = body.profile  # remember for subsequent discover calls
        identity = validate_credentials(session)

        delegated_admin_warning: Optional[str] = None
        try:
            sl_client = session.client("securitylake")
            lakes = sl_client.list_data_lakes().get("dataLakes", [])
            if not lakes:
                delegated_admin_warning = (
                    "No Security Lake data lakes were found in this account. "
                    "If this account is not the Security Lake delegated administrator, "
                    "discovery results may be incomplete."
                )
        except Exception:
            delegated_admin_warning = (
                "Could not verify Security Lake delegated administrator status. "
                "Discovery results may be incomplete if this is not the delegated admin account."
            )

        return ValidateCredentialsResponse(
            account_id=identity["account_id"],
            arn=identity["arn"],
            region=identity["region"],
            delegated_admin_warning=delegated_admin_warning,
        )

    # ------------------------------------------------------------------
    # /api/health — liveness check
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> dict:
        """Return a simple liveness response."""
        return {"status": "ok"}

    # ------------------------------------------------------------------
    # GET /api/discover — SSE stream of discovery progress + final report
    # ------------------------------------------------------------------

    @app.get("/api/discover")
    async def discover(region: Optional[str] = Query(default=None), profile: Optional[str] = Query(default=None)) -> EventSourceResponse:
        """Stream discovery progress events via SSE, then emit the complete report."""
        _touch_state()

        async def event_generator() -> AsyncGenerator[dict, None]:
            # Use profile from query param, falling back to the one stored during validate-credentials
            effective_profile = profile or _state.get("profile")
            async for event in run_discovery(region_override=region, profile=effective_profile):
                if event.report is not None:
                    payload = json.dumps(
                        {
                            "type": "complete",
                            "report": json.loads(event.report.model_dump_json()),
                        }
                    )
                else:
                    data: dict = {
                        "type": "progress",
                        "step": event.step,
                        "completed": event.completed,
                        "total": event.total,
                        "status": event.status,
                    }
                    if event.message is not None:
                        data["message"] = event.message
                    payload = json.dumps(data)

                yield {"data": payload}

        return EventSourceResponse(event_generator())

    # ------------------------------------------------------------------
    # POST /api/plan — build generation plan from report + options
    # ------------------------------------------------------------------

    @app.post("/api/plan", response_model=GenerationPlan)
    async def plan(body: PlanRequest) -> GenerationPlan:
        """Accept a DiscoveryReport + PlanOptions, return a GenerationPlan."""
        _touch_state()
        try:
            generation_plan = build_plan(body.report, body.options)
            _state["discovery_report"] = body.report
            _state["generation_plan"] = generation_plan
            _state["iac_files"] = None  # reset; caller must POST /api/generate next
            return generation_plan
        except Exception as exc:
            raise PlanningError(str(exc)) from exc

    # ------------------------------------------------------------------
    # POST /api/generate — generate IaC files from a GenerationPlan
    # ------------------------------------------------------------------

    @app.post("/api/generate", response_model=list[IaCFileMetadata])
    async def generate(plan_body: GenerationPlan) -> list[IaCFileMetadata]:
        """Accept a GenerationPlan, run the appropriate IaC generator, and return
        file metadata (filename + deployment_order) for preview.

        The full IaCFile list (including content) is stored in ``_state`` for
        the subsequent GET /api/export endpoint.

        Generator selection is based on ``plan_body.options.iac_format``:
        - ``cloudformation`` → :class:`CloudFormationGenerator`
        - ``cdk``            → :class:`CDKGenerator`
        - ``terraform``      → :class:`TerraformGenerator`

        Raises:
            PlanningError: propagated as HTTP 500 by the exception handler.
        """
        _touch_state()
        try:
            fmt = plan_body.options.iac_format
            if fmt == IaCFormat.CDK:
                generator: CloudFormationGenerator | CDKGenerator | TerraformGenerator = CDKGenerator()
            elif fmt == IaCFormat.TERRAFORM:
                generator = TerraformGenerator()
            else:
                generator = CloudFormationGenerator()

            iac_files = generator.generate_all(plan_body)

            # Store full files (with content) for GET /api/export
            _state["generation_plan"] = plan_body
            _state["iac_files"] = iac_files

            # Return metadata only — omit content for preview
            return [
                IaCFileMetadata(filename=f.filename, deployment_order=f.deployment_order)
                for f in iac_files
            ]
        except Exception as exc:
            raise PlanningError(f"IaC generation failed: {exc}") from exc

    # ------------------------------------------------------------------
    # GET /api/export — stream ZIP archive as application/zip
    # M-1: Optional ?redact=true query parameter
    # ------------------------------------------------------------------

    @app.get("/api/export")
    async def export(redact: bool = Query(default=False)) -> Response:
        """Assemble and return the IaC package as a ZIP download."""
        _touch_state()
        generation_plan: Optional[GenerationPlan] = _state.get("generation_plan")
        discovery_report: Optional[DiscoveryReport] = _state.get("discovery_report")
        iac_files: Optional[list[IaCFile]] = _state.get("iac_files")

        if generation_plan is None or iac_files is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "No generation plan or IaC files available. "
                    "Call POST /api/plan and POST /api/generate first."
                ),
            )

        if discovery_report is None:
            from datetime import datetime, timezone

            discovery_report = DiscoveryReport(
                generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                account_id="unknown",
                identity_arn="unknown",
                region="unknown",
                data_lakes=[],
                sources=[],
                subscribers=[],
                org_accounts=[],
                org_units=[],
            )

        try:
            zip_bytes = package_zip(generation_plan, iac_files, discovery_report, redact=redact)
        except Exception as exc:
            raise PlanningError(f"ZIP assembly failed: {exc}") from exc

        filename = zip_filename()
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    # ------------------------------------------------------------------
    # GET /api/check-updates — check AWS docs for new data sources
    # ------------------------------------------------------------------

    @app.get("/api/check-updates")
    def check_updates_endpoint() -> dict:
        """Check AWS documentation for new data sources not yet supported by this tool."""
        from sl2cw.utils.check_updates import check_for_updates

        result = check_for_updates(timeout=10)
        return {
            "success": result.success,
            "is_current": result.is_current,
            "new_data_sources": result.new_data_sources,
            "new_resource_types": result.new_resource_types,
            "new_catalog_entries": result.new_catalog_entries,
            "valid_telemetry_source_types": result.valid_telemetry_source_types,
            "error": result.error,
        }

    # ------------------------------------------------------------------
    # GET /api/data-sources — return the supported data source registry
    # ------------------------------------------------------------------

    @app.get("/api/data-sources")
    async def data_sources_endpoint() -> list[dict]:
        """Return the list of supported data sources and their telemetry mappings."""
        from sl2cw.data_sources import DATA_SOURCES

        _touch_state()
        return [
            {
                "source_name": ds.source_name,
                "display_name": ds.display_name,
                "resource_type": ds.resource_type,
                "telemetry_type": ds.telemetry_type,
                "telemetry_source_types": ds.telemetry_source_types,
                "log_group_pattern": ds.log_group_pattern,
                "cw_data_source_name": ds.cw_data_source_name,
                "cw_data_source_type": ds.cw_data_source_type,
                "telemetry_config": ds.telemetry_config,
                "is_complete": ds.is_complete,
            }
            for ds in DATA_SOURCES
        ]

    # ------------------------------------------------------------------
    # POST /api/data-sources/auto-add — auto-add new sources from AWS docs
    # ------------------------------------------------------------------

    @app.post("/api/data-sources/auto-add")
    async def auto_add_data_sources(body: AutoAddRequest = AutoAddRequest()) -> JSONResponse:
        """Check AWS docs and auto-add skeleton entries for new data sources."""
        import asyncio
        from sl2cw.utils.auto_add_sources import auto_add_new_sources

        try:
            added = await asyncio.to_thread(auto_add_new_sources, dry_run=body.dry_run)
            return JSONResponse(content={
                "success": True,
                "added": added,
                "dry_run": body.dry_run,
                "message": f"{'Would add' if body.dry_run else 'Added'} {len(added)} new source(s)." if added else "No new sources to add.",
            })
        except Exception as exc:
            logger.exception("auto-add failed")
            return JSONResponse(content={"success": False, "added": [], "dry_run": body.dry_run, "message": "Operation failed"})

    # ------------------------------------------------------------------
    # PUT /api/data-sources/:source_name — update a data source definition
    # M-6: Validate telemetry_config keys against allowed set
    # ------------------------------------------------------------------

    @app.put("/api/data-sources/{source_name}")
    def update_data_source(source_name: str, body: DataSourceUpdate) -> dict:
        """Update a data source definition via JSON overrides file.

        Writes to data_source_overrides.json instead of modifying Python source,
        avoiding code execution risks from importlib.reload().
        """
        import json
        import pathlib
        from filelock import FileLock
        from sl2cw.data_sources import DATA_SOURCE_BY_NAME, OVERRIDES_PATH, _load_overrides

        _touch_state()

        if source_name not in DATA_SOURCE_BY_NAME:
            raise HTTPException(status_code=404, detail=f"Data source '{source_name}' not found.")

        # Validate telemetry_type if provided
        if body.telemetry_type is not None and body.telemetry_type not in ("Logs", "Metrics"):
            raise HTTPException(status_code=400, detail="telemetry_type must be 'Logs' or 'Metrics'")

        # M-6: Validate telemetry_config keys
        if body.telemetry_config is not None:
            invalid_keys = set(body.telemetry_config.keys()) - _ALLOWED_TELEMETRY_CONFIG_KEYS
            if invalid_keys:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid telemetry_config keys: {sorted(invalid_keys)}. "
                           f"Allowed keys: {sorted(_ALLOWED_TELEMETRY_CONFIG_KEYS)}",
                )

        # Build the updates dict from non-None fields
        updates: dict = {}
        if body.display_name is not None:
            updates["display_name"] = body.display_name
        if body.resource_type is not None:
            updates["resource_type"] = body.resource_type
        if body.telemetry_type is not None:
            updates["telemetry_type"] = body.telemetry_type
        if body.telemetry_source_types is not None:
            updates["telemetry_source_types"] = body.telemetry_source_types
        if body.log_group_pattern is not None:
            updates["log_group_pattern"] = body.log_group_pattern
        if body.telemetry_config is not None:
            updates["telemetry_config"] = body.telemetry_config

        if not updates:
            return {"success": True, "message": "No changes needed."}

        # Read-modify-write the overrides JSON with file locking (cross-platform)
        lock_path = OVERRIDES_PATH.with_suffix(".lock")
        with FileLock(lock_path):
            if OVERRIDES_PATH.exists():
                overrides = json.loads(OVERRIDES_PATH.read_text())
            else:
                overrides = {}

            # Merge updates into existing overrides for this source
            existing = overrides.get(source_name, {})
            existing.update(updates)
            overrides[source_name] = existing

            OVERRIDES_PATH.write_text(json.dumps(overrides, indent=2))

        # Reload overrides into memory (no importlib.reload, no exec)
        _load_overrides()

        return {"success": True, "message": f"Updated '{source_name}'."}

    # ------------------------------------------------------------------
    # GET /api/valid-telemetry-source-types — from API docs
    # ------------------------------------------------------------------

    @app.get("/api/valid-telemetry-source-types")
    def valid_telemetry_source_types_endpoint() -> dict:
        """Return the valid TelemetrySourceTypes and ResourceTypes from the AWS API docs."""
        from sl2cw.utils.check_updates import check_for_updates

        result = check_for_updates(timeout=10)
        return {
            "valid_types": result.valid_telemetry_source_types if result.success else [],
            "valid_resource_types": sorted(result.valid_resource_types) if result.success else [],
        }

    # ------------------------------------------------------------------
    # Static files — React build served at /
    # Mount last so API routes take precedence.
    # ------------------------------------------------------------------

    if _WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=str(_WEB_DIST), html=True), name="static")

    return app


# Module-level app instance used by uvicorn and other importers.
app = create_app()
