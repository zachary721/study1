"""Shared dependencies for the HTTP routes."""

from typing import Annotated

from fastapi import Depends, Request

from ..repository import SQLiteTrips


def get_repository(request: Request) -> SQLiteTrips:
    return request.app.state.trips


TripRepository = Annotated[SQLiteTrips, Depends(get_repository)]
