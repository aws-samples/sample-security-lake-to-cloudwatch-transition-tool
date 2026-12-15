"""CloudFormation helper: preview with change sets, deploy, delete.

Every function here that changes anything is reached only from ``sl2cw apply --apply``
or ``sl2cw destroy --apply``, except the change set itself: a preview creates a change set
(and, for a stack that does not exist yet, the empty stack CloudFormation needs to hold it)
and removes both again.

sl2cw only updates or deletes stacks that carry the tag ``created-by=sl2cw``, so a stack with
the same name made by someone else is never touched.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from botocore.exceptions import ClientError

OWNER_TAG_KEY = "created-by"
OWNER_TAG_VALUE = "sl2cw"

SUCCESS_STATES = {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
FAILED_STATES = {
    "CREATE_FAILED",
    "ROLLBACK_COMPLETE",
    "ROLLBACK_FAILED",
    "UPDATE_ROLLBACK_COMPLETE",
    "UPDATE_ROLLBACK_FAILED",
    "UPDATE_FAILED",
    "DELETE_FAILED",
}
# States from which a stack can be updated with a change set.
_UPDATABLE = {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "IMPORT_COMPLETE", "IMPORT_ROLLBACK_COMPLETE"}
_NO_CHANGES_HINTS = ("didn't contain changes", "No updates are to be performed")


class StackError(Exception):
    """A deployment step failed. The message is safe to show to the user."""


@dataclass
class StackSpec:
    key: str  # "01", "02", ...
    label: str
    stack_name: str
    template_body: str
    parameters: dict[str, str] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)


@dataclass
class ChangeSetInfo:
    name: str
    change_type: str  # CREATE | UPDATE | REPLACE
    empty: bool
    changes: list[str]
    created_stack: bool = False  # this call created the empty REVIEW_IN_PROGRESS stack
    preview_only: bool = False  # nothing was created in AWS (a REPLACE preview)
    id: str = ""  # change set ARN; the name stops resolving once a CREATE change set has run


def _code(exc: ClientError) -> str:
    return exc.response.get("Error", {}).get("Code", "")


def _msg(exc: ClientError) -> str:
    return exc.response.get("Error", {}).get("Message", str(exc))


class CfnDeployer:
    def __init__(
        self,
        client: Any,
        *,
        echo: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
        poll_seconds: float = 10.0,
        timeout_seconds: float = 3600.0,
    ) -> None:
        self.client = client
        self.echo = echo
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds

    # -- errors ---------------------------------------------------------

    def _call(self, op: str, **kwargs: Any) -> Any:
        """Call a CloudFormation operation and turn API errors into StackError."""
        try:
            return getattr(self.client, op)(**kwargs)
        except ClientError as exc:
            raise StackError(f"CloudFormation {op} failed ({_code(exc)}): {_msg(exc)}") from exc

    # -- status ---------------------------------------------------------

    def describe_stack(self, name: str) -> Optional[dict]:
        try:
            stacks = self.client.describe_stacks(StackName=name)["Stacks"]
        except ClientError as exc:
            if _code(exc) == "ValidationError" and "does not exist" in _msg(exc):
                return None
            raise StackError(f"CloudFormation describe_stacks failed ({_code(exc)}): {_msg(exc)}") from exc
        return stacks[0] if stacks else None

    def stack_status(self, name: str) -> Optional[str]:
        stack = self.describe_stack(name)
        return stack["StackStatus"] if stack else None

    @staticmethod
    def is_owned(stack: dict) -> bool:
        tags = {t.get("Key"): t.get("Value") for t in stack.get("Tags", [])}
        return tags.get(OWNER_TAG_KEY) == OWNER_TAG_VALUE

    def template_parameters(self, template_body: str) -> list[str]:
        resp = self._call("validate_template", TemplateBody=template_body)
        return [p["ParameterKey"] for p in resp.get("Parameters", [])]

    # -- change sets ----------------------------------------------------

    def create_change_set(self, spec: StackSpec, *, preview: bool = False) -> ChangeSetInfo:
        stack = self.describe_stack(spec.stack_name)
        status = stack["StackStatus"] if stack else None
        created_stack = False

        if status == "ROLLBACK_COMPLETE":
            # A first create that failed. It must be deleted before it can be created again.
            if not self.is_owned(stack):
                raise StackError(
                    f"Stack {spec.stack_name} exists in ROLLBACK_COMPLETE but was not created by sl2cw. "
                    "Delete it yourself or choose another --stack-prefix."
                )
            if preview:
                return ChangeSetInfo("", "REPLACE", False, ["Delete the earlier failed stack, then create it again"], preview_only=True)
            self.delete_stack(spec.stack_name)
            status = None

        if status is None:
            change_type, created_stack = "CREATE", True
        elif status == "REVIEW_IN_PROGRESS":
            # A pending create (for example from an interrupted run). Add a change set to it;
            # it is not ours to delete.
            change_type = "CREATE"
        elif status.endswith("IN_PROGRESS"):
            raise StackError(f"Stack {spec.stack_name} is busy ({status}). Wait for it to finish and run again.")
        elif status == "UPDATE_ROLLBACK_FAILED":
            raise StackError(
                f"Stack {spec.stack_name} is in UPDATE_ROLLBACK_FAILED. Continue the rollback in the CloudFormation console "
                "(skip the failed resources if needed), then run again."
            )
        elif status not in _UPDATABLE:
            raise StackError(
                f"Stack {spec.stack_name} is in {status} and cannot be updated. Look at its events in the CloudFormation "
                "console and delete it if it is safe to do so."
            )
        else:
            if not self.is_owned(stack):
                raise StackError(
                    f"Stack {spec.stack_name} already exists but was not created by sl2cw, so it will not be changed. "
                    "Choose another --stack-prefix or remove the existing stack."
                )
            change_type = "UPDATE"

        name = f"sl2cw-{int(time.time())}-{uuid.uuid4().hex[:6]}"
        kwargs: dict[str, Any] = {
            "StackName": spec.stack_name,
            "ChangeSetName": name,
            "ChangeSetType": change_type,
            "TemplateBody": spec.template_body,
            "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in spec.parameters.items()],
            "Tags": [{"Key": OWNER_TAG_KEY, "Value": OWNER_TAG_VALUE}],
        }
        if spec.capabilities:
            kwargs["Capabilities"] = spec.capabilities
        resp = self._call("create_change_set", **kwargs)

        info = ChangeSetInfo(name, change_type, False, [], created_stack=created_stack, id=resp.get("Id", name) if isinstance(resp, dict) else name)
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                desc = self._call("describe_change_set", ChangeSetName=info.id)
            except (StackError, KeyboardInterrupt):
                # An interrupt here would otherwise leak the empty stack a new change set sits in.
                self.discard_preview(spec, info)
                raise
            state = desc["Status"]
            if state == "CREATE_COMPLETE":
                info.changes = [self._describe_change(c) for c in desc.get("Changes", [])]
                return info
            if state == "FAILED":
                reason = desc.get("StatusReason", "")
                if any(h in reason for h in _NO_CHANGES_HINTS):
                    info.empty = True
                    self.discard_preview(spec, info)
                    return info
                self.discard_preview(spec, info)
                raise StackError(f"Could not create a change set for {spec.stack_name}: {reason}")
            if time.monotonic() > deadline:
                self.discard_preview(spec, info)
                raise StackError(f"Timed out creating a change set for {spec.stack_name}.")
            self.sleep(min(self.poll_seconds, 5))

    @staticmethod
    def _describe_change(change: dict) -> str:
        rc = change.get("ResourceChange", {})
        action = rc.get("Action", "?")
        replacement = " (replacement)" if rc.get("Replacement") == "True" else ""
        return f"{action} {rc.get('LogicalResourceId', '?')} ({rc.get('ResourceType', '?')}){replacement}"

    def discard_preview(self, spec: StackSpec, info: ChangeSetInfo) -> None:
        """Remove a preview change set and, if this call created it, the empty stack that holds it."""
        if info.preview_only or not info.name:
            return
        try:
            self.client.delete_change_set(ChangeSetName=info.id or info.name, **({} if info.id else {"StackName": spec.stack_name}))
        except ClientError:
            pass
        if info.created_stack:
            stack = self.describe_stack(spec.stack_name)
            if stack and stack["StackStatus"] == "REVIEW_IN_PROGRESS":
                # Wait for the deletion so a quick re-run does not find a stack that is still going away.
                self.delete_stack(spec.stack_name)

    # -- execute --------------------------------------------------------

    def execute(self, spec: StackSpec, info: ChangeSetInfo) -> str:
        if info.empty:
            return "UNCHANGED"
        self._call("execute_change_set", ChangeSetName=info.id or info.name, **({} if info.id else {"StackName": spec.stack_name}))
        return self._wait_for_execution(spec.stack_name, info.id or info.name)

    def _wait_for_execution(self, stack_name: str, change_set: str) -> str:
        """Wait for the change set to finish executing.

        The change set's own execution status decides the outcome. Right after ExecuteChangeSet an
        updated stack can still report its previous, terminal status, so the stack status alone
        could be read as success or failure of an operation that has barely started.
        """
        deadline = time.monotonic() + self.timeout_seconds
        last_progress = ""
        while True:
            cs = self._call("describe_change_set", ChangeSetName=change_set)
            execution = cs.get("ExecutionStatus", "")
            status = self.stack_status(stack_name)
            if status is None:
                raise StackError(f"Stack {stack_name} disappeared while waiting.")
            settled = not status.endswith("IN_PROGRESS")
            if execution == "EXECUTE_COMPLETE":
                if status in SUCCESS_STATES:
                    return status
                if settled:
                    raise StackError(f"Stack {stack_name} ended in {status}.")
            elif execution == "EXECUTE_FAILED":
                if settled:
                    reasons = self.failure_reasons(stack_name)
                    detail = "; ".join(reasons) if reasons else (cs.get("StatusReason") or "no failure reason reported")
                    raise StackError(f"Stack {stack_name} ended in {status}: {detail}")
            elif not execution:
                # No execution status reported: fall back to the stack status.
                if status in SUCCESS_STATES:
                    return status
                if status in FAILED_STATES:
                    reasons = self.failure_reasons(stack_name)
                    raise StackError(f"Stack {stack_name} ended in {status}: {'; '.join(reasons) or 'no failure reason reported'}")
            progress = f"  {stack_name}: {status}"
            if progress != last_progress:
                self.echo(progress)
                last_progress = progress
            if time.monotonic() > deadline:
                raise StackError(f"Timed out after {int(self.timeout_seconds)}s waiting for {stack_name} ({status}).")
            self.sleep(self.poll_seconds)

    def failure_reasons(self, stack_name: str, limit: int = 5) -> list[str]:
        try:
            events = self.client.describe_stack_events(StackName=stack_name).get("StackEvents", [])
        except ClientError:
            return []
        out: list[str] = []
        for ev in events:
            if "FAILED" in ev.get("ResourceStatus", "") and ev.get("ResourceStatusReason"):
                out.append(f"{ev.get('LogicalResourceId', '?')}: {ev['ResourceStatusReason']}")
            if len(out) >= limit:
                break
        return out

    # -- delete ---------------------------------------------------------

    def delete_stack(self, name: str) -> None:
        self._call("delete_stack", StackName=name)
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            status = self.stack_status(name)
            if status is None or status == "DELETE_COMPLETE":
                return
            if status == "DELETE_FAILED":
                reasons = self.failure_reasons(name)
                raise StackError(f"Could not delete {name}: {'; '.join(reasons) or 'no reason reported'}")
            if time.monotonic() > deadline:
                raise StackError(f"Timed out deleting {name} ({status}).")
            self.sleep(self.poll_seconds)
