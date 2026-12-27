"""Private, bounded replay ledger; callers own persistence, ACL and leases.

Digests detect corrupted/mismatched checkpoints, not hostile database writers.
Never accept this object from an untrusted client as authenticated proof.
"""

from copy import deepcopy
import hashlib
import json
from typing import Awaitable, Callable

from app.services.ai_grounding import GroundingError


CheckpointCallback = Callable[[dict], Awaitable[None]]
_STAGES = {"planning", "retrieving", "synthesizing", "auditing", "repairing", "final_audit"}
_MAX_RECORDS = 10  # Five retrieval groups plus the existing maximum five model calls.


def _digest(value: object) -> str:
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise GroundingError("research_checkpoint:invalid_json") from exc
    return hashlib.sha256(raw.encode()).hexdigest()


class ResearchReplay:
    def __init__(self, *, request: dict, temporal_reference: dict, checkpoint: dict | None,
                 on_checkpoint: CheckpointCallback | None, combine_evidence: Callable[[list], list]):
        self.callback = on_checkpoint
        self.combine_evidence = combine_evidence
        self.cursor = 0
        request_digest = _digest(request)
        if checkpoint is None:
            self.state = {"version":1, "request_digest":request_digest,
                "temporal_reference":deepcopy(temporal_reference), "stage":"planning",
                "evidence":[], "records":[], "pending":None}
            return
        if not isinstance(checkpoint, dict):
            raise GroundingError("research_checkpoint:invalid_schema")
        state = deepcopy(checkpoint)
        integrity = state.pop("integrity_digest", None)
        if (set(state) != {"version", "request_digest", "temporal_reference", "stage", "evidence", "records", "pending"}
                or type(state["version"]) is not int or state["version"] != 1
                or state["request_digest"] != request_digest or integrity != _digest(state)
                or not isinstance(state["stage"], str) or state["stage"] not in _STAGES
                or not isinstance(state["records"], list) or len(state["records"]) > _MAX_RECORDS
                or not isinstance(state["evidence"], list) or len(state["evidence"]) > 25
                or not isinstance(state["temporal_reference"], dict)):
            raise GroundingError("research_checkpoint:invalid_or_mismatched")
        for record in state["records"]:
            self._validate_record(record, completed=True)
        if state["pending"] is not None:
            self._validate_record(state["pending"], completed=False)
        groups = [record["response"] for record in state["records"] if record["kind"] == "retrieval"]
        if state["evidence"] != combine_evidence(groups):
            raise GroundingError("research_checkpoint:evidence_mismatch")
        self.state = state

    @staticmethod
    def _validate_record(record, *, completed):
        fields = {"kind", "stage", "request_digest"} | ({"response"} if completed else set())
        if (not isinstance(record, dict) or set(record) != fields
                or record["kind"] not in ("model", "retrieval")
                or not isinstance(record["stage"], str) or record["stage"] not in _STAGES
                or not isinstance(record["request_digest"], str) or len(record["request_digest"]) != 64):
            raise GroundingError("research_checkpoint:invalid_record")
        if completed:
            response = record["response"]
            if record["kind"] == "retrieval":
                if (not isinstance(response, list) or len(response) > 5
                        or any(not isinstance(item, dict) or not isinstance(item.get("chunk_content"), str)
                               for item in response)):
                    raise GroundingError("research_checkpoint:invalid_evidence")
            elif (not isinstance(response, dict) or set(response) - {"content", "model", "token_count"}
                    or not isinstance(response.get("content"), str)):
                raise GroundingError("research_checkpoint:invalid_model_response")

    @property
    def temporal_reference(self):
        return deepcopy(self.state["temporal_reference"])

    async def _save(self):
        if self.callback is not None:
            snapshot = deepcopy(self.state)
            snapshot["integrity_digest"] = _digest(snapshot)
            await self.callback(snapshot)

    async def call(self, *, kind: str, stage: str, request: dict, invoke: Callable[[], Awaitable]):
        key = {"kind":kind, "stage":stage, "request_digest":_digest(request)}
        if self.cursor < len(self.state["records"]):
            record = self.state["records"][self.cursor]
            if {name:record[name] for name in key} != key:
                raise GroundingError("research_checkpoint:request_mismatch")
            self.cursor += 1
            return deepcopy(record["response"])
        if self.cursor >= _MAX_RECORDS:
            raise GroundingError("research_checkpoint:call_limit")
        if self.state["pending"] is not None and self.state["pending"] != key:
            raise GroundingError("research_checkpoint:pending_mismatch")
        self.state.update(stage=stage, pending=key)
        await self._save()  # The caller commits/ends its read transaction and fences ownership.
        response = await invoke()
        if kind == "model" and isinstance(response, dict):
            response = {name:response[name] for name in ("content", "model", "token_count") if name in response}
        record = {**key, "response":deepcopy(response)}
        self._validate_record(record, completed=True)
        _digest(record)  # A durable record must be JSON, not live SDK/ORM objects.
        self.state["records"].append(record)
        self.state["pending"] = None
        if kind == "retrieval":
            self.state["evidence"] = self.combine_evidence([
                item["response"] for item in self.state["records"] if item["kind"] == "retrieval"])
        self.cursor += 1
        await self._save()
        return deepcopy(response)

    def finish(self):
        if self.cursor != len(self.state["records"]) or self.state["pending"] is not None:
            raise GroundingError("research_checkpoint:unused_records")
