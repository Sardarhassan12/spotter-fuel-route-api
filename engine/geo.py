"""Spherical geometry on a mean-radius Earth, in statute miles."""

import math

import numpy as np
from numpy.typing import ArrayLike, NDArray

EARTH_RADIUS_MI = 3958.8
METERS_PER_MILE = 1609.344


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two points given in degrees."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2 - lng1)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(min(1.0, math.sqrt(h)))


def haversine_miles_array(
    lat1: ArrayLike, lng1: ArrayLike, lat2: ArrayLike, lng2: ArrayLike
) -> NDArray[np.float64]:
    """Vectorised haversine_miles with NumPy broadcasting."""
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = np.radians(np.asarray(lng2) - np.asarray(lng1))
    h = np.sin(d_phi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(d_lambda / 2) ** 2
    return np.asarray(2 * EARTH_RADIUS_MI * np.arcsin(np.minimum(1.0, np.sqrt(h))))


def unit_vectors(lat: ArrayLike, lng: ArrayLike) -> NDArray[np.float64]:
    """Points on the unit sphere. Euclidean (chord) distance between these vectors is
    monotonic in great-circle distance, so a KD-tree over them answers "within N miles"
    exactly, which a tree over raw degrees cannot (longitude shrinks with latitude)."""
    phi, lam = np.radians(lat), np.radians(lng)
    return np.column_stack((np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)))


def chord_for_miles(miles: float) -> float:
    return float(2 * np.sin(miles / (2 * EARTH_RADIUS_MI)))


def miles_for_chord(chord: ArrayLike) -> NDArray[np.float64]:
    return np.asarray(2 * EARTH_RADIUS_MI * np.arcsin(np.clip(np.asarray(chord) / 2, 0.0, 1.0)))


def densify(
    lat: NDArray[np.float64], lng: NDArray[np.float64], step_miles: float
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Insert points so no segment is longer than step_miles.

    Returns the new latitudes, longitudes and the cumulative distance at each point.
    Linear interpolation in degrees is fine at this spacing (sub-metre error).
    """
    seg = haversine_miles_array(lat[:-1], lng[:-1], lat[1:], lng[1:])
    pieces = np.maximum(1, np.ceil(seg / step_miles).astype(np.int64))
    starts = np.repeat(np.arange(len(seg)), pieces)
    offsets = np.arange(pieces.sum()) - np.repeat(np.cumsum(pieces) - pieces, pieces)
    t = (offsets + 1) / np.repeat(pieces, pieces)
    out_lat = np.concatenate(([lat[0]], lat[starts] + (lat[starts + 1] - lat[starts]) * t))
    out_lng = np.concatenate(([lng[0]], lng[starts] + (lng[starts + 1] - lng[starts]) * t))
    step = haversine_miles_array(out_lat[:-1], out_lng[:-1], out_lat[1:], out_lng[1:])
    return out_lat, out_lng, np.concatenate(([0.0], np.cumsum(step)))


def encode_polyline(coordinates: NDArray[np.float64], precision: int = 5) -> str:
    """Google encoded polyline of (lat, lng) rows; readable by most map tools."""
    scaled = np.round(np.asarray(coordinates) * 10**precision).astype(np.int64)
    deltas = np.diff(scaled, axis=0, prepend=np.zeros((1, 2), dtype=np.int64))
    chunks: list[str] = []
    for value in deltas.ravel().tolist():
        value = ~(value << 1) if value < 0 else value << 1
        while value >= 0x20:
            chunks.append(chr((0x20 | (value & 0x1F)) + 63))
            value >>= 5
        chunks.append(chr(value + 63))
    return "".join(chunks)


def decode_polyline(encoded: str, precision: int = 5) -> list[tuple[float, float]]:
    values: list[int] = []
    current = shift = 0
    for char in encoded:
        byte = ord(char) - 63
        current |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:
            values.append(~(current >> 1) if current & 1 else current >> 1)
            current = shift = 0
    lat = lng = 0
    points = []
    for d_lat, d_lng in zip(values[0::2], values[1::2], strict=True):
        lat, lng = lat + d_lat, lng + d_lng
        points.append((lat / 10**precision, lng / 10**precision))
    return points
