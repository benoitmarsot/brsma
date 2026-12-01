# Author: benoitmarsot

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import UUID, uuid4

from api_errors import Problem
from ledger.dto import Sell, TaxLot
from ledger.service import _allocate_sale, _money
from portfolio.config_dto import Allocation, Assignment, Restriction
from portfolio.valuation_dto import (
    AccountDrift, AssetDrift, Order, PreviewLotMethod, Proposal, Security, SelectedLot, SleeveDrift,
    SleevePreview, Snapshot, TradeConstraint, Warning,
)


_ZERO = Fraction(0)
_MONEY_UNITS = 10**8
AssetID = UUID | None


@dataclass
class Position:
    quantity: Decimal
    basis: Decimal


@dataclass
class SleeveState:
    id: UUID
    name: str
    version: int
    is_default: bool
    cash: Decimal
    assignment: Assignment | None
    allocations: dict[AssetID, Allocation] = field(default_factory=dict)
    positions: dict[UUID, Position] = field(default_factory=dict)
    lots: dict[UUID, list[TaxLot]] = field(default_factory=dict)


@dataclass
class AccountState:
    id: UUID
    version: int
    ledger_version: int
    restrictions: list[Restriction]
    sleeves: list[SleeveState]


@dataclass
class TargetSet:
    master: dict[AssetID, Fraction]
    permitted: dict[AssetID, Fraction]
    tolerance: dict[AssetID, Fraction]
    blocked: dict[UUID, list[UUID]]
    warnings: list[Warning]


def _weight(value: Fraction) -> Decimal:
    return Decimal(round(value * 10**12)).scaleb(-12)


def _floor_quantity(value: Fraction, increment: Decimal) -> Decimal:
    units = (value // Fraction(increment)) * Fraction(increment) * 10**12
    return _quantity(int(units))


def _quantity(units: int) -> Decimal:
    if units >= 10**28:
        raise Problem(422, "QUANTITY_OVERFLOW", "The proposed quantity exceeds the ledger range.")
    return Decimal(units).scaleb(-12)


def targets(
    sleeve: SleeveState, securities: dict[UUID, Security], restrictions: list[Restriction],
) -> TargetSet:
    master = {asset: Fraction(allocation.target_weight) for asset, allocation in sleeve.allocations.items()}
    tolerance = {asset: Fraction(allocation.tolerance) for asset, allocation in sleeve.allocations.items()}
    blocked: dict[UUID, list[UUID]] = {}
    for asset in sorted(set(sleeve.positions) | {asset for asset in master if asset is not None}):
        security = securities[asset]
        matches = []
        for restriction in restrictions:
            if restriction.type == "SECURITY":
                try:
                    matched = UUID(restriction.value) == asset
                except ValueError as exc:
                    raise Problem(422, "UNRESOLVED_RESTRICTION", "A security restriction cannot be evaluated.") from exc
            elif restriction.type == "SECTOR":
                if not security.sector or security.sector == "UNKNOWN":
                    if master.get(asset, _ZERO) > 0 and security.status == "ACTIVE":
                        raise Problem(422, "UNRESOLVED_RESTRICTION", f"Sector metadata is missing for {security.symbol}.")
                    continue
                matched = security.sector == restriction.value
            else:
                matched = restriction.value in security.esg_tags
            if matched:
                matches.append(restriction.id)
        if matches:
            blocked[asset] = matches
    if sleeve.assignment is None:
        return TargetSet(master, {}, tolerance, blocked, ["UNASSIGNED_MODEL"])
    if None not in master or sum(master.values(), _ZERO) != 1:
        raise Problem(409, "INVALID_PINNED_MODEL", "The pinned model has invalid published weights.")
    noncash = 1 - master[None]
    eligible = sum((weight for asset, weight in master.items() if asset is not None and asset not in blocked), _ZERO)
    permitted = {asset: weight for asset, weight in master.items()}
    warnings: list[Warning] = []
    if noncash and not eligible:
        permitted = {asset: _ZERO for asset in master}
        permitted[None] = Fraction(1)
        warnings.append("ALL_NONCASH_TARGETS_RESTRICTED")
    elif eligible:
        for asset in (asset for asset in master if asset is not None):
            permitted[asset] = _ZERO if asset in blocked else master[asset] * noncash / eligible
    return TargetSet(master, permitted, tolerance, blocked, warnings)


def required_prices(sleeve: SleeveState, target: TargetSet) -> set[UUID]:
    return set(sleeve.positions) | {
        asset for asset, weight in target.permitted.items() if asset is not None and weight > 0
    }


def _values(quantities: dict[UUID, Decimal], cash: Decimal, prices: dict[UUID, Decimal]) -> dict[AssetID, Fraction]:
    return {None: Fraction(cash), **{
        asset: Fraction(quantity) * Fraction(prices[asset]) for asset, quantity in quantities.items() if quantity
    }}


def _drift(
    sleeve: SleeveState, target: TargetSet, securities: dict[UUID, Security],
    quantities: dict[UUID, Decimal], values: dict[AssetID, Fraction],
) -> SleeveDrift:
    nav = sum(values.values(), _ZERO)
    assigned = sleeve.assignment is not None
    assets = [None, *sorted({asset for asset in target.master if asset is not None} | set(quantities))]
    result: list[AssetDrift] = []
    for asset in assets:
        value = values.get(asset, _ZERO)
        master = target.master.get(asset, _ZERO) if assigned else None
        effective = target.permitted.get(asset, _ZERO) if assigned else None
        tolerance = target.tolerance.get(asset, _ZERO) if assigned else None
        actual = value / nav if nav else None
        difference = actual - master if actual is not None and master is not None else None
        effective_diff = actual - effective if actual is not None and effective is not None else None
        quantity = quantities.get(asset, Decimal(0)) if asset is not None else None
        result.append(AssetDrift(
            security_id=asset, symbol=securities[asset].symbol if asset is not None else None, quantity=quantity,
            asset_value=_money(value), modeled=asset in target.master,
            unmodeled_holding=assigned and asset not in target.master and bool(quantity),
            restriction_ids=target.blocked.get(asset, []) if asset is not None else [],
            actual_weight=_weight(actual) if actual is not None else None,
            master_target_weight=_weight(master) if master is not None else None,
            effective_target_weight=_weight(effective) if effective is not None else None,
            tolerance=_weight(tolerance) if tolerance is not None else None,
            drift=_weight(difference) if difference is not None else None,
            outside_tolerance=abs(difference) > tolerance if difference is not None and tolerance is not None else None,
            effective_drift=_weight(effective_diff) if effective_diff is not None else None,
            outside_effective_tolerance=(
                abs(effective_diff) > tolerance if effective_diff is not None and tolerance is not None else None
            ),
        ))
    return SleeveDrift(
        sleeve_id=sleeve.id, sleeve_name=sleeve.name, sleeve_version=sleeve.version,
        assignment=sleeve.assignment, nav=_money(nav),
        status="UNASSIGNED_MODEL" if not assigned else "CALCULATED" if nav else "NOT_CALCULABLE",
        assets=result, warnings=target.warnings,
    )


def account_drift(
    account: AccountState, target_sets: dict[UUID, TargetSet], securities: dict[UUID, Security], snapshot: Snapshot,
) -> AccountDrift:
    prices = {price.security_id: price.price for price in snapshot.prices}
    sleeves = []
    nav = _ZERO
    for sleeve in account.sleeves:
        quantities = {asset: pos.quantity for asset, pos in sleeve.positions.items()}
        values = _values(quantities, sleeve.cash, prices)
        nav += sum(values.values(), _ZERO)
        sleeves.append(_drift(sleeve, target_sets[sleeve.id], securities, quantities, values))
    return AccountDrift(
        account_id=account.id, account_version=account.version, ledger_version=account.ledger_version,
        nav=_money(nav), snapshot=snapshot, active_restrictions=account.restrictions, sleeves=sleeves,
    )


def _allocate_flow(navs: dict[UUID, Fraction], flow: Decimal, default_id: UUID | None) -> dict[UUID, Decimal]:
    total = sum(navs.values(), _ZERO)
    if Fraction(flow) < -total:
        raise Problem(422, "WITHDRAWAL_EXCEEDS_NAV", "The requested withdrawal exceeds account NAV.")
    assigned = {sleeve: Decimal(0) for sleeve in navs}
    if not flow:
        return assigned
    if not total:
        if default_id is None:
            raise Problem(422, "NO_DEFAULT_SLEEVE", "A zero-NAV deposit requires an active default sleeve.")
        assigned[default_id] = flow
        return assigned

    units = abs(int(Fraction(flow) * _MONEY_UNITS))
    shares = {sleeve: units * nav / total for sleeve, nav in navs.items() if nav > 0}
    integral = {sleeve: int(share) for sleeve, share in shares.items()}
    remainder = units - sum(integral.values())
    candidates = sorted(shares, key=lambda key: (integral[key] - shares[key], key))
    if flow < 0:
        candidates = [sleeve for sleeve in candidates if integral[sleeve] + 1 <= navs[sleeve] * _MONEY_UNITS]
    if len(candidates) < remainder:
        raise Problem(422, "WITHDRAWAL_EXCEEDS_SLEEVE_NAV", "The withdrawal cannot be split at the ledger's cash precision.")
    for sleeve in candidates[:remainder]:
        integral[sleeve] += 1
    sign = -1 if flow < 0 else 1
    for sleeve, portion in integral.items():
        assigned[sleeve] = Decimal(sign * portion).scaleb(-8)
    return assigned


def _sale(
    sleeve: SleeveState, asset: UUID, quantity: Decimal, price: Decimal, value: Decimal, method: PreviewLotMethod,
    snapshot: Snapshot,
) -> Order:
    sale = Sell.model_validate({
        "type": "SELL", "sleeve_id": sleeve.id, "security_id": asset, "quantity": format(quantity, ".12f"),
        "unit_price": format(price, ".12f"), "trade_date": snapshot.retrieved_at.date().isoformat(),
        "lot_method": method,
    })
    disposals = _allocate_sale(sale, sleeve.lots[asset], value, False)
    return Order(
        side="SELL", security_id=asset, quantity=quantity, price=price, estimated_value=value,
        estimated_gain_loss=_money(sum((Fraction(item.realized_gain_loss) for item in disposals), _ZERO)),
        selected_lots=[SelectedLot(
            lot_id=item.tax_lot_id, quantity=item.quantity, estimated_proceeds=item.net_proceeds,
            estimated_basis=item.basis_removed, estimated_gain_loss=item.realized_gain_loss,
        ) for item in disposals],
    )


def _preview_sleeve(
    sleeve: SleeveState, target: TargetSet, securities: dict[UUID, Security], prices: dict[UUID, Decimal],
    nav: Fraction, flow: Decimal, method: PreviewLotMethod, snapshot: Snapshot,
) -> SleevePreview:
    quantities = {asset: pos.quantity for asset, pos in sleeve.positions.items()}
    cash = Fraction(sleeve.cash) + Fraction(flow)
    post_nav = nav + Fraction(flow)
    orders: list[Order] = []
    constraints: list[TradeConstraint] = []
    warnings = target.warnings.copy()
    floor = None
    if post_nav < 0:
        raise Problem(422, "WITHDRAWAL_EXCEEDS_SLEEVE_NAV", f"The rounded withdrawal exceeds NAV for {sleeve.name}.")
    if sleeve.assignment is None:
        if cash < 0:
            raise Problem(422, "UNASSIGNED_MODEL", f"The withdrawal for {sleeve.name} requires sales without a model.")
    else:
        floor = max(
            target.permitted[None] * post_nav, Fraction(sleeve.assignment.minimum_cash_amount),
            Fraction(sleeve.assignment.minimum_cash_weight) * post_nav,
        )
        if floor > post_nav:
            raise Problem(422, "INFEASIBLE_CASH_FLOOR", f"The cash floor exceeds post-flow NAV for {sleeve.name}.")
        # Round the minimum up to a spendable monetary unit, without rounding target weights.
        cash_minimum = Fraction(-(-floor * _MONEY_UNITS // 1), _MONEY_UNITS)
        if post_nav:
            noncash = 1 - target.permitted[None]
            permitted = {
                asset: weight * (post_nav - floor) / (post_nav * noncash) if noncash else _ZERO
                for asset, weight in target.permitted.items() if asset is not None
            }
            permitted[None] = floor / post_nav
            target = TargetSet(target.master, permitted, target.tolerance, target.blocked, warnings)
        assets = required_prices(sleeve, target)
        gaps = {
            asset: target.permitted.get(asset, _ZERO) * post_nav
            - Fraction(quantities.get(asset, Decimal(0))) * Fraction(prices[asset])
            for asset in assets
        }
        for asset in sorted(assets, key=lambda key: (gaps[key], key)):
            gap = gaps[asset]
            threshold = target.tolerance.get(asset, _ZERO) * post_nav
            if gap >= 0 or (-gap <= threshold and cash >= cash_minimum):
                continue
            if securities[asset].status != "ACTIVE":
                if "ARCHIVED_SECURITY" not in warnings:
                    warnings.append("ARCHIVED_SECURITY")
                constraints.append(TradeConstraint(security_id=asset, code="ARCHIVED_SECURITY"))
                continue
            price = prices[asset]
            size = _floor_quantity(-gap / Fraction(price), securities[asset].quantity_increment)
            value = _money(Fraction(size) * Fraction(price))
            if Fraction(size) * Fraction(price) < -gap:
                constraints.append(TradeConstraint(security_id=asset, code="QUANTITY_INCREMENT"))
            if size and not value:
                constraints.append(TradeConstraint(security_id=asset, code="MINIMUM_TRADE_VALUE"))
            if size and value:
                orders.append(_sale(sleeve, asset, size, price, value, method, snapshot))
                quantities[asset] = _weight(Fraction(quantities[asset]) - Fraction(size))
                cash += Fraction(value)
        if cash < cash_minimum:
            raise Problem(422, "CASH_FLOOR_UNREACHABLE", f"Permitted sales cannot raise the required cash for {sleeve.name}.")
        for asset in sorted(assets, key=lambda key: (-gaps[key], key)):
            gap = gaps[asset]
            if gap <= target.tolerance.get(asset, _ZERO) * post_nav:
                continue
            if securities[asset].status != "ACTIVE":
                if "ARCHIVED_SECURITY" not in warnings:
                    warnings.append("ARCHIVED_SECURITY")
                constraints.append(TradeConstraint(security_id=asset, code="ARCHIVED_SECURITY"))
                continue
            price = prices[asset]
            budget = min(gap, cash - cash_minimum)
            size = _floor_quantity(budget / Fraction(price), securities[asset].quantity_increment)
            value = _money(Fraction(size) * Fraction(price))
            if budget < gap:
                constraints.append(TradeConstraint(security_id=asset, code="INSUFFICIENT_AVAILABLE_CASH"))
            if Fraction(size) * Fraction(price) < budget:
                constraints.append(TradeConstraint(security_id=asset, code="QUANTITY_INCREMENT"))
            if size and not value:
                constraints.append(TradeConstraint(security_id=asset, code="MINIMUM_TRADE_VALUE"))
            if size and value:
                orders.append(Order(
                    side="BUY", security_id=asset, quantity=size, price=price, estimated_value=value,
                    estimated_gain_loss=None, selected_lots=[],
                ))
                quantities[asset] = _quantity(int((Fraction(quantities.get(asset, Decimal(0))) + Fraction(size)) * 10**12))
                cash -= Fraction(value)
        floor = cash_minimum
    residual_cash = _money(cash)
    residual = _drift(sleeve, target, securities, quantities, _values(quantities, residual_cash, prices))
    if any(asset.outside_effective_tolerance for asset in residual.assets):
        warnings.append("RESIDUAL_DRIFT")
    residual.warnings = warnings
    return SleevePreview(
        sleeve_id=sleeve.id, cash_flow=flow, post_flow_nav=_money(post_nav),
        minimum_cash=_money(floor) if floor is not None else None,
        residual_cash=residual_cash, orders=orders, constraints=constraints, residual=residual,
    )


def proposal(
    account: AccountState, target_sets: dict[UUID, TargetSet], securities: dict[UUID, Security],
    snapshot: Snapshot, flow: Decimal, method: PreviewLotMethod,
) -> Proposal:
    prices = {price.security_id: price.price for price in snapshot.prices}
    navs = {
        sleeve.id: sum(_values({asset: pos.quantity for asset, pos in sleeve.positions.items()}, sleeve.cash, prices).values(), _ZERO)
        for sleeve in account.sleeves
    }
    portions = _allocate_flow(navs, flow, next((sleeve.id for sleeve in account.sleeves if sleeve.is_default), None))
    sleeves = [
        _preview_sleeve(sleeve, target_sets[sleeve.id], securities, prices, navs[sleeve.id], portions[sleeve.id], method, snapshot)
        for sleeve in account.sleeves
    ]
    return Proposal(
        id=uuid4(), created_at=snapshot.retrieved_at, expires_at=snapshot.retrieved_at + timedelta(minutes=15),
        lot_method=method, requested_net_cash_flow=flow, requires_posted_flow_and_fresh_preview=bool(flow),
        current=account_drift(account, target_sets, securities, snapshot),
        security_metadata=sorted(securities.values(), key=lambda item: item.id), sleeves=sleeves,
        estimated_gain_loss=_money(sum((
            Fraction(order.estimated_gain_loss) for sleeve in sleeves for order in sleeve.orders
            if order.estimated_gain_loss is not None
        ), _ZERO)),
        warnings=list(dict.fromkeys(warning for sleeve in sleeves for warning in sleeve.residual.warnings)),
    )
