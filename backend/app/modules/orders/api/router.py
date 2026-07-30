"""Aggregates every Orders module route file into a single router mounted
by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.orders.api import backoffice_routes, checkout_routes, order_routes, seller_routes

orders_router = APIRouter()

orders_router.include_router(checkout_routes.router)
orders_router.include_router(order_routes.router)
orders_router.include_router(seller_routes.router)
orders_router.include_router(backoffice_routes.router)
