"""Customer, carrier account, and phone number ownership independent of media."""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .capacity import CallRoute, CarrierAccount, PlanLimit, parse_plan_limit

IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
PHONE_NUMBER = re.compile(r"\+[1-9][0-9]{6,14}")


def identifier(value: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid customer, account, or number identifier")
    return value


def phone_number(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Use an E.164 phone number")
    normalized = value if value.startswith("+") else "+" + value
    if not PHONE_NUMBER.fullmatch(normalized):
        raise ValueError("Use an E.164 phone number")
    return normalized


def plan_limit(value: object) -> PlanLimit:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        return parse_plan_limit(value)
    raise ValueError("Invalid capacity limit")


def required_secret(name: str) -> str:
    secret = os.environ.get(name, "")
    if not secret:
        raise ValueError(f"Missing configured environment variable {name}")
    return secret


@dataclass(frozen=True, slots=True)
class Customer:
    customer_id: str
    limit: PlanLimit
    token: str = field(default="", repr=False)
    recording_mode: str | None = None
    capacity_account_id: str | None = None
    capacity_account_limit: PlanLimit = "unlimited"


@dataclass(frozen=True, slots=True)
class Account:
    capacity: CarrierAccount
    owner_customer_id: str | None
    auth_token: str = field(repr=False)
    auth_id: str = field(default="", repr=False)
    legacy: bool = False

    @property
    def scope(self) -> str:
        return self.capacity.provider if self.legacy else (
            f"{self.capacity.provider}@{self.capacity.reference}"
        )


@dataclass(frozen=True, slots=True)
class NumberBinding:
    number_id: str
    customer: Customer
    account: Account
    number: str | None
    limit: PlanLimit
    route_limit: PlanLimit = "unlimited"
    direction: str = "both"

    def route(self, runtime: str) -> CallRoute:
        return CallRoute(
            "websocket", self.account.capacity, runtime, self.route_limit,
            self.customer.customer_id, self.customer.limit, self.number_id, self.limit,
            capacity_account_id=self.customer.capacity_account_id,
            capacity_account_limit=self.customer.capacity_account_limit,
        )


class Directory:
    def __init__(self, customers: list[Customer], accounts: list[Account], numbers: list[NumberBinding]):
        self.customers = {x.customer_id: x for x in customers}
        self.accounts = {x.capacity.reference: x for x in accounts}
        self.numbers = {x.number_id: x for x in numbers}
        if (len(self.customers), len(self.accounts), len(self.numbers)) != (
            len(customers), len(accounts), len(numbers),
        ):
            raise ValueError("Customer, carrier account and number IDs must be unique")
        tokens = [customer.token for customer in customers if customer.token]
        if len(set(tokens)) != len(tokens):
            raise ValueError("Customer authentication tokens must be distinct")
        if len({(x.account.scope, x.number) for x in numbers}) != len(numbers):
            raise ValueError("A carrier number can only route to one customer")
        for binding in numbers:
            owner = binding.account.owner_customer_id
            if owner is not None and owner != binding.customer.customer_id:
                raise ValueError("A customer-owned carrier account cannot serve another customer")

    @classmethod
    def load(cls, legacy_route: CallRoute, auth_token: str) -> "Directory":
        config_path = os.getenv("VOICE_CUSTOMERS_CONFIG")
        if not config_path:
            token = os.getenv("VOICE_CUSTOMER_TOKEN", "")
            if token and len(token) < 32:
                raise ValueError("The customer token must contain at least 32 characters")
            customer = Customer(
                "default", plan_limit(os.getenv("VOICE_CUSTOMER_MAX_CALLS", "unlimited")),
                token,
            )
            if not auth_token:
                return cls([customer], [], [])
            if legacy_route.account is None:
                raise ValueError("Legacy carrier account is missing")
            account = Account(
                legacy_route.account, None, auth_token, os.getenv("VOBIZ_AUTH_ID", ""), legacy=True,
            )
            number = os.getenv("VOICE_PHONE_NUMBER")
            binding = NumberBinding(
                "default", customer, account, phone_number(number) if number else None,
                plan_limit(os.getenv("VOICE_NUMBER_MAX_CALLS", "unlimited")), legacy_route.limit,
            )
            return cls([customer], [account], [binding])

        data = json.loads(Path(config_path).read_text())
        customers = []
        for raw in data.get("customers", []):
            token = required_secret(raw["token_env"])
            if len(token) < 32:
                raise ValueError("Customer tokens must contain at least 32 characters")
            recording_mode = raw.get("recording_mode")
            if recording_mode not in {None, "off", "provider", "platform"}:
                raise ValueError("Invalid customer recording mode")
            customers.append(Customer(identifier(raw["id"]), plan_limit(raw["concurrency"]), token, recording_mode))
        by_customer = {x.customer_id: x for x in customers}
        accounts = []
        for raw in data.get("accounts", []):
            owner = raw.get("owner_customer_id")
            if owner is not None and owner not in by_customer:
                raise ValueError("Unknown carrier account owner")
            auth_id = required_secret(raw["auth_id_env"]) if raw.get("auth_id_env") else ""
            accounts.append(Account(
                CarrierAccount(identifier(raw["provider"]), identifier(raw["id"]), plan_limit(raw["concurrency"])),
                owner, required_secret(raw["auth_token_env"]), auth_id,
            ))
        by_account = {x.capacity.reference: x for x in accounts}
        numbers = [
            NumberBinding(
                identifier(raw["id"]), by_customer[raw["customer_id"]], by_account[raw["account_id"]],
                phone_number(raw["number"]), plan_limit(raw["concurrency"]),
                plan_limit(raw.get("route_concurrency", "unlimited")),
            )
            for raw in data.get("numbers", [])
        ]
        if not customers:
            raise ValueError("Configure at least one customer")
        return cls(customers, accounts, numbers)

    def inbound(self, account: Account, to: str) -> NumberBinding | None:
        candidates = [x for x in self.numbers.values() if x.account == account]
        if len(candidates) == 1 and candidates[0].number is None and candidates[0].direction in ("inbound", "both"):
            return candidates[0]
        try:
            normalized = phone_number(to)
        except ValueError:
            return None
        return next((x for x in candidates if x.number == normalized and x.direction in ("inbound", "both")), None)

    def direct_route(self, customer_id: str, channel: str, runtime: str) -> CallRoute:
        customer = self.customers[customer_id]
        return CallRoute(
            "direct-websocket", None, runtime, customer_id=customer_id,
            customer_limit=customer.limit, channel=channel,
            capacity_account_id=customer.capacity_account_id,
            capacity_account_limit=customer.capacity_account_limit,
        )
