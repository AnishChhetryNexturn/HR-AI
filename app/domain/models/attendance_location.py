from dataclasses import dataclass

@dataclass
class AttendanceLocation:
    latitude: float | None = None
    longitude: float | None = None
    accuracy: float | None = None
    altitude: float | None = None
    location: str | None = None