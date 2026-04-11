"""Typed models for Otter.ai API responses.

These dataclasses normalize the raw API response shapes (which use
inconsistent field names and types) into a stable, predictable interface
for callers. The original `raw` dict is preserved on every instance in
case callers need to inspect fields that aren't explicitly modeled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class Speech:
    """A typed Otter.ai speech (recording).

    Field notes:
        created_at:    Unix timestamp (seconds).
        duration:      Total length in seconds.
        modified_time: Unix timestamp of the last modification, or None
                       if the API response didn't include one.
        folder_id:     The containing folder's ID, or None if unfiled.
        folder_name:   The containing folder's name when the API embeds
                       the full folder object in the speech; otherwise
                       None (call get_folder_map() to resolve).
        raw:           The untouched source dict, for accessing fields
                       not covered above.
    """

    otid: str
    speech_id: str
    title: str
    created_at: int
    duration: int
    modified_time: Optional[int]
    folder_id: Optional[int]
    folder_name: Optional[str]
    raw: Dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api_dict(cls, data: Dict[str, Any]) -> "Speech":
        """Build a Speech from a raw /speeches API entry."""
        folder = data.get("folder")
        folder_id: Optional[int] = None
        folder_name: Optional[str] = None
        if isinstance(folder, dict):
            folder_id = folder.get("id")
            folder_name = folder.get("folder_name")
        elif isinstance(folder, int) and folder > 0:
            folder_id = folder

        modified_raw = data.get("modified_time")
        modified_time = int(modified_raw) if modified_raw is not None else None

        return cls(
            otid=data["otid"],
            speech_id=data["speech_id"],
            title=data.get("title", ""),
            created_at=int(data.get("created_at", 0)),
            duration=int(data.get("duration", 0)),
            modified_time=modified_time,
            folder_id=folder_id,
            folder_name=folder_name,
            raw=data,
        )


@dataclass
class Folder:
    """A typed Otter.ai folder."""

    id: int
    folder_name: str
    speech_count: int
    raw: Dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api_dict(cls, data: Dict[str, Any]) -> "Folder":
        """Build a Folder from a raw /folders API entry."""
        return cls(
            id=data["id"],
            folder_name=data.get("folder_name", ""),
            speech_count=data.get("speech_count", 0),
            raw=data,
        )
