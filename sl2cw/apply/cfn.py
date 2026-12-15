"""CloudFormation helper: preview with change sets, deploy, delete.

Every function here that changes anything is reached only from ``sl2cw apply --apply``
or ``sl2cw destroy --apply``. Previews create a change set and remove it again.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from botocore.exceptions import ClientError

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
    change_type: str  # CREATE | UPDATE
    empty: bool
    changes: list[str]


def _code(exc: ClientError) -> str:
    return exc.response.get("Error", {}).get("Code", "")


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

    # -- status ---------------------------------------------------------

    def stack_status(self, name: str) -> Optional[str]:
        try:
            stacks = self.client.describe_stacks(StackName=name)["Stacks"]
        except ClientError as exc:
            if _code(exc) == "ValidationError":
                return None
            raise
        return stacks[0]["StackStatus"] if stacks else None

    def template_parameters(self, template_body: str) -> list[str]:
        resp = self.client.validate_template(TemplateBody=template_body)
        return [p["ParameterKey"] for p in resp.get("Parameters", [])]

    # -- change sets ----------------------------------------------------

    def create_change_set(self, spec: StackSpec) -> ChangeSetInfo:
        status = self.stack_status(spec.stack_name)
        if status in {"ROLLBACK_COMPLETE", "REVIEW_IN_PROGRESS"}:
            # A stack whose first create failed, or a leftover preview, cannot be updated.
            self.delete_stack(spec.stack_name)
            status = None
        if status and status.endswith("IN_PROGRESS"):
            raise StackError(f"Stack {spec.stack_name} is busy ({status}). Wait for it to finish and run again.")
        if status == "UPDATE_ROLLBACK_FAILED":
            raise StackError(
                f"Stack {spec.stack_name} is in UPDATE_ROLLBACK_FAILED. Continue the rollback in the CloudFormation console "
                "(skip the failed resources if needed), then run again."
            )
        change_type = "UPDATE" if status else "CREATE"
        name = f"sl2cw-{int(time.time())}"
        kwargs: dict[str, Any] = {
            "StackName": spec.stack_name,
            "ChangeSetName": name,
            "ChangeSetType": change_type,
            "TemplateBody": spec.template_body,
            "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in spec.parameters.items()],
            "Tags": [{"Key": "created-by", "Value": "sl2cw"}],
        }
        if spec.capabilities:
            kwargs["Capabilities"] = spec.capabilities
        self.client.create_change_set(**kwargs)

        deadline = time.monotonic() + self.timeout_seconds
        while True:
            desc = self.client.describe_change_set(StackName=spec.stack_name, ChangeSetName=name)
            state = desc["Status"]
            if state == "CREATE_COMPLETE":
                changes = [self._describe_change(c) for c in desc.get("Changes", [])]
                return ChangeSetInfo(name, change_type, False, changes)
            if state == "FAILED":
                reason = desc.get("StatusReason", "")
                if any(h in reason for h in _NO_CHANGES_HINTS):
                    self._delete_change_set(spec.stack_name, name)
                    return ChangeSetInfo(name, change_type, True, [])
                self._discard(spec.stack_name, name, change_type)
                raise StackError(f"Could not create a change set for {spec.stack_name}: {reason}")
            if time.monotonic() > deadline:
                self._discard(spec.stack_name, name, change_type)
                raise StackError(f"Timed out creating a change set for {spec.stack_name}.")
            self.sleep(min(self.poll_seconds, 5))

    @staticmethod
    def _describe_change(change: dict) -> str:
        rc = change.get("ResourceChange", {})
        action = rc.get("Action", "?")
        replacement = " (replacement)" if rc.get("Replacement") == "True" else ""
        return f"{action} {rc.get('LogicalResourceId', '?')} ({rc.get('ResourceType', '?')}){replacement}"

    def discard_preview(self, spec: StackSpec, info: ChangeSetInfo) -> None:
        """Remove a change set made only for preview, and the empty stack a CREATE change set leaves."""
        self._discard(spec.stack_name, info.name, info.change_type)

    def _discard(self, stack_name: str, change_set: str, change_type: str) -> None:
        self._delete_change_set(stack_name, change_set)
        if change_type == "CREATE" and self.stack_status(stack_name) == "REVIEW_IN_PROGRESS":
            # Wait for the deletion so a quick re-run does not find a stack that is still being removed.
            self.delete_stack(stack_name)

    def _delete_change_set(self, stack_name: str, change_set: str) -> None:
        try:
            self.client.delete_change_set(StackName=stack_name, ChangeSetName=change_set)
        except ClientError:
            pass

    # -- execute --------------------------------------------------------

    def execute(self, spec: StackSpec, info: ChangeSetInfo) -> str:
        if info.empty:
            return "UNCHANGED"
        self.client.execute_change_set(StackName=spec.stack_name, ChangeSetName=info.name)
        return self._wait_for_stack(spec.stack_name)

    def _wait_for_stack(self, stack_name: str) -> str:
        deadline = time.monotonic() + self.timeout_seconds
        last_progress = ""
        while True:
            status = self.stack_status(stack_name)
            if status in SUCCESS_STATES:
                return status
            if status in FAILED_STATES:
                reasons = self.failure_reasons(stack_name)
                detail = "; ".join(reasons) if reasons else "no failure reason reported"
                raise StackError(f"Stack {stack_name} ended in {status}: {detail}")
            if status is None:
                raise StackError(f"Stack {stack_name} disappeared while waiting.")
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
        self.client.delete_stack(StackName=name)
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
