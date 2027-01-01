import copy
from dataclasses import replace

import numpy as np
from loguru import logger
from rich.console import Console
from rich.table import Table

from . import rebalancing_helper
from .asset import Asset
from .band_rendering import render_band_rebalance_table
from .band_targets import (
    RebalancePlan,
    build_band_rebalance_plan,
    build_rebalance_plan,
    cash_inclusive_allocation,
)
from .courtage import (
    amount_in_common_currency,
    normalize_courtage_profile,
    resolve_courtage_profile,
    trade_fee_breakdown,
    uses_common_currency_settlement,
)
from .money import Cash

_console = Console()
_BAND_RETARGET_TOLERANCE = 1e-6


def _format_fee_cell(amount: float) -> str:
    amount_fmt = f"{amount:,.0f}"
    if amount > 0:
        return f"[green]{amount_fmt}[/green]"
    return f"[dim]{amount_fmt}[/dim]"


class TargetException(Exception):
    """
    Exception raised when target is not valid.
    """

    def __init__(self, message, target, total):
        self.message = message
        self.target = target
        self.total = total


class Portfolio:
    """
    Portfolio class.

    Defines a :class:`.Portfolio` of :class:`.Asset` s and :class:`.Cash` and performs rebalancing of the portfolio.

    """

    def __init__(self):
        """
        Initialization.
        """
        self._assets = {}
        self._cash = {}
        self._is_selling_allowed = False
        self._common_currency = "EUR"
        self._conversion_cost = 0.0
        self._courtage_profile = None

    @property
    def common_currency(self):
        """
        str: Currency used as the pivot for allocation and optimisation calculations.
        """
        return self._common_currency

    @common_currency.setter
    def common_currency(self, currency):
        self._common_currency = currency.upper()

    @property
    def conversion_cost(self):
        """
        float: Currency conversion cost as a fraction (e.g. 0.0025 for 0.25%).
        Applied when buying or selling assets denominated in a currency other than
        the common currency (e.g. Nordnet's 0.25% FX spread).
        """
        return self._conversion_cost

    @conversion_cost.setter
    def conversion_cost(self, cost):
        self._conversion_cost = float(cost)

    @property
    def courtage_profile(self):
        """
        str | None: Optional broker courtage schedule used for per-trade fees.
        """
        return self._courtage_profile

    @courtage_profile.setter
    def courtage_profile(self, profile):
        self._courtage_profile = normalize_courtage_profile(profile)

    @property
    def cash(self):
        """
        Dict[str, Cash]: Portfolio's dictionary of cash. The keys are currency symbols.
        """

        return self._cash

    @cash.setter
    def cash(self, cash):
        self._cash = cash

    def add_cash(self, amount, currency):
        """
        Adds cash to portfolio.

        Args:
            amount (float) : Amount of cash
            currency (str) : Currency of cash
        """

        if currency.upper() not in self._cash:
            self._cash[currency.upper()] = Cash(amount, currency)
        else:
            self._cash[currency.upper()].amount += amount

    def easy_add_cash(self, amounts, currencies):
        """
        An easy way of adding cash of various currencies to portfolio.

        Args:
            amounts (Sequence[float]): Amounts of cash from different curriencies.
            currencies (Sequence[str]): Specifies curriency of each of the amounts. Must be  in the same order as ``amounts``.

        """
        assert len(amounts) == len(currencies), (
            "`amounts` and `currencies` should be of the same length."
        )
        for amount, currency in zip(amounts, currencies, strict=True):
            self._cash[currency.upper()] = Cash(amount, currency)

    @property
    def assets(self):
        """
        Dict[str, Asset]: Dictionary of assets in portfolio. The keys of the dictionary are the tickers of the assets.


        No setter allowed.
        """
        return self._assets

    @property
    def selling_allowed(self):
        """
        bool: Flag indicating if selling of assets is allowed or not when rebalancing portfolio.
        """
        return self._is_selling_allowed

    @selling_allowed.setter
    def selling_allowed(self, flag):
        self._is_selling_allowed = flag

    def add_asset(self, asset):
        """
        Adds specified :class:`.Asset` to the portfolio.

        Args:
            asset (Asset): Asset to add to portfolio.
        """
        self._assets[asset.ticker] = copy.deepcopy(asset)

    def easy_add_assets(self, tickers, quantities):
        """
        An easy way to add multiple assets to portfolio.

        Args:
            tickers (Sequence[str]): Ticker of assets in portfolio.
            quantities (Sequence[float]): Quantities of respective assets in portfolio. Must be in the same order as ``tickers``.
        """

        assert len(tickers) == len(quantities), (
            "`names` and `quantities` must be of the same length."
        )

        for ticker, quantity in zip(tickers, quantities, strict=True):
            self._assets[ticker] = Asset(ticker, quantity)

    def asset_allocation(self):
        """
        Computes the portfolio's asset allocation.


        Returns:
            Dict[str, Asset]: Asset allocation of the portfolio (in %). The keys of the dictionary are the tickers of the assets.
        """

        # Obtain all market values in 1 currency (doesn't matter which)
        total_value = self.market_value(self._common_currency)

        total_value = max(
            1.0, total_value
        )  # protect against division by 0 (total_value = 0, means new portfolio)

        asset_allocation = {}
        for name, asset in self._assets.items():
            asset_allocation[name] = (
                asset.market_value_in(self._common_currency) / total_value * 100.0
            )

        return asset_allocation

    def market_value(self, currency):
        """
        Computes the total market value of the assets in the portfolio.

        Args:
            currency (str): The currency in which to obtain the value.

        Returns:
            float: The total market value of the assets in the portfolio.
        """

        total = 0.0
        for asset in self.assets.values():
            total += asset.market_value_in(currency)

        return total

    def cash_value(self, currency):
        """
        Computes the cash value in the portfolio.

        Args:
            currency (str): The currency in which to obtain the value.

        Returns:
            float: The total cash value in the portfolio.
        """

        total = 0.0
        for cash in self.cash.values():
            total += cash.amount_in(currency)

        return total

    def value(self, currency):
        """
        Computes the total value (cash and assets) in the portfolio.

        Args:
            currency (str): The currency in which to obtain the value.

        Returns:
            float: The total value in the portfolio.
        """

        return self.market_value(currency) + self.cash_value(currency)

    def buy_asset(self, ticker, quantity):
        """
        Buys (or sells) the specified amount of an asset.

        Args:
            ticker (str): Ticker of asset to buy.
            quantity (int): If positive, it is the quantity to buy. If negative, it is the quantity to sell.

        Return:
            float: Cost of transaction (in asset's own currency)
        """

        if quantity == 0:
            return 0.00

        asset = self.assets[ticker]
        cost = asset.buy(quantity)
        if self._uses_common_currency_settlement():
            converted_amount = amount_in_common_currency(
                cost,
                asset.currency,
                self._common_currency,
            )
            fees = self._trade_fee_breakdown(
                cost,
                asset.currency,
                asset=asset,
                courtage_exempt=asset.fractional,
            )
            self.add_cash(-converted_amount - fees.total_fee, self._common_currency)
        else:
            self.add_cash(-cost, asset.currency)
        return cost

    def _effective_courtage_profile(self, asset=None):
        return resolve_courtage_profile(
            self._courtage_profile,
            getattr(asset, "courtage_profile", None) if asset is not None else None,
        )

    def _trade_fee_breakdown(
        self,
        amount: float,
        currency: str,
        *,
        asset=None,
        courtage_exempt: bool = False,
    ):
        return trade_fee_breakdown(
            amount,
            currency,
            self._common_currency,
            self._conversion_cost,
            self._effective_courtage_profile(asset),
            courtage_exempt=courtage_exempt,
        )

    def _uses_common_currency_settlement(self) -> bool:
        return uses_common_currency_settlement(
            self._conversion_cost,
            self._courtage_profile,
            self._assets.values(),
        )

    def exchange_currency(
        self, to_currency, from_currency, to_amount=None, from_amount=None
    ):
        """
        Performs currency exchange in Portfolio.

        Args:
            to_currency (str): Currency to which to perform the exchange
            from_currency (str): Currency from which to perform the exchange
            to_amount (float, optional): If specified, it is the amount to which we want to convert
            from_amount (float, optional): If specified, it is the amount from which we want to convert

        Note: either the `to_amount` or `from_amount` needs to be specifed.
        """

        from_currency = from_currency.upper()
        to_currency = to_currency.upper()

        # add cash instances of both currencies to portfolio if non-existent
        self.add_cash(0.0, from_currency)
        self.add_cash(0.0, to_currency)

        if to_amount is None and from_amount is None:
            raise Exception("Argument `to_amount` or `from_amount` must be specified.")

        if to_amount is not None and from_amount is not None:
            raise Exception(
                "Please specify only `to_amount` or `from_amount`, not both."
            )

        if to_amount is not None:
            from_amount = (
                self.cash[to_currency].exchange_rate(from_currency) * to_amount
            )
        elif from_amount is not None:
            to_amount = (
                self.cash[from_currency].exchange_rate(to_currency) * from_amount
            )

        self.add_cash(to_amount, to_currency)
        assert from_amount is not None
        self.add_cash(-from_amount, from_currency)

    def _validate_target_total(self, target_allocation):
        target_allocation_np = np.fromiter(target_allocation.values(), dtype=float)
        target_total = np.sum(target_allocation_np)

        if float(target_total) != 100.0:
            raise TargetException(
                "Target allocation must sum up to 100%.",
                target_allocation_np,
                target_total,
            )

        return target_allocation_np

    def _render_rebalance_table(
        self,
        balanced_portfolio,
        new_units,
        prices,
        cost,
        exchange_history,
        old_allocation,
        new_allocation,
        target_allocation,
        largest_discrepancy,
    ):
        show_names = any(a.name is not None for a in balanced_portfolio.assets.values())

        table = Table(show_header=True, header_style="bold")
        if show_names:
            table.add_column("Name", max_width=35, no_wrap=True, overflow="ellipsis")
        else:
            table.add_column("Ticker")
        table.add_column("Price", justify="right")
        table.add_column("Δ Units", justify="right")
        table.add_column("Amount", justify="right")
        table.add_column("CCY")
        table.add_column("Courtage", justify="center")
        table.add_column(
            f"Courtage Fee {balanced_portfolio.common_currency}",
            justify="right",
        )
        table.add_column(
            f"FX Fee {balanced_portfolio.common_currency}",
            justify="right",
        )
        table.add_column("Old %", justify="right")
        table.add_column("New %", justify="right")
        table.add_column("Target %", justify="right")

        for ticker in balanced_portfolio.assets:
            asset = balanced_portfolio.assets[ticker]
            is_winding_down = target_allocation[ticker] == 0.0
            row_style = "dim" if is_winding_down else ""

            qty = new_units[ticker]
            amt = cost[ticker]
            fees = balanced_portfolio._trade_fee_breakdown(
                amt,
                prices[ticker][1],
                asset=asset,
                courtage_exempt=asset.fractional,
            )
            qty_fmt = f"{qty:,d}" if isinstance(qty, int) else f"{qty:,.2f}"
            if qty > 0:
                qty_str = f"[green]{qty_fmt}[/green]"
                amt_str = f"[green]{amt:,.0f}[/green]"
            elif qty < 0:
                qty_str = f"[red]{qty_fmt}[/red]"
                amt_str = f"[red]{amt:,.0f}[/red]"
            else:
                qty_str = f"[dim]{qty_fmt}[/dim]"
                amt_str = f"[dim]{amt:,.0f}[/dim]"

            new_a = new_allocation[ticker]
            tgt_a = target_allocation[ticker]
            new_alloc_str = (
                f"[yellow]{new_a:.2f}[/yellow]"
                if abs(new_a - tgt_a) > 0.5
                else f"{new_a:.2f}"
            )

            asset_label = asset.name or ticker if show_names else ticker
            row = [asset_label]
            row += [
                f"{prices[ticker][0]:,.2f}",
                qty_str,
                amt_str,
                prices[ticker][1],
                fees.courtage_class if fees.courtage_class != "—" else "[dim]—[/dim]",
                _format_fee_cell(fees.courtage_fee),
                _format_fee_cell(fees.fx_fee),
                f"{old_allocation[ticker]:.2f}",
                new_alloc_str,
                f"{tgt_a:.2f}",
            ]
            table.add_row(*row, style=row_style)

        _console.print()
        _console.print(table)
        _console.print(
            "Largest discrepancy between new and target allocation: "
            f"[bold]{largest_discrepancy:.2f}%[/bold]"
        )

        if exchange_history:
            noun = "conversions are" if len(exchange_history) > 1 else "conversion is"
            _console.print(
                f"\nBefore making the above purchases, the following currency {noun} required:"
            )
            for (
                from_amount,
                from_currency,
                to_amount,
                to_currency,
                rate,
            ) in exchange_history:
                _console.print(
                    f"  {from_amount:.0f} {from_currency} → {to_amount:.0f} {to_currency} "
                    f"at a rate of {rate:.4f}"
                )

        _console.print("\nRemaining cash:")
        if balanced_portfolio._uses_common_currency_settlement():
            common = balanced_portfolio._common_currency
            _console.print(f"  {balanced_portfolio.cash[common].amount:,.0f} {common}")
        else:
            for cash in balanced_portfolio.cash.values():
                _console.print(f"  {cash.amount:,.0f} {cash.currency}")

    def _retarget_fractional_band_slack(
        self,
        plan: RebalancePlan,
        balanced_portfolio,
    ) -> RebalancePlan:
        """Reassign integer underfill to tradable fractional assets with band room."""
        common = balanced_portfolio._common_currency
        common_cash = 0.0
        for cash in balanced_portfolio.cash.values():
            if abs(cash.amount) <= _BAND_RETARGET_TOLERANCE:
                continue
            if cash.currency != common:
                return plan
            common_cash += cash.amount

        if common_cash <= _BAND_RETARGET_TOLERANCE:
            return plan

        portfolio_value = balanced_portfolio.value(common)
        if portfolio_value <= 0.0:
            return plan

        achieved_allocation = cash_inclusive_allocation(balanced_portfolio)
        reducible_targets = {
            ticker: plan.effective_targets[ticker]
            - achieved_allocation.get(ticker, 0.0)
            for ticker, asset in self.assets.items()
            if not asset.fractional
            and plan.effective_targets.get(ticker, 0.0)
            > achieved_allocation.get(ticker, 0.0) + _BAND_RETARGET_TOLERANCE
        }
        total_reducible = sum(reducible_targets.values())
        if total_reducible <= _BAND_RETARGET_TOLERANCE:
            return plan

        recipient_headroom = {}
        for ticker, asset in self.assets.items():
            if not asset.fractional or ticker in plan.locked_tickers:
                continue
            if plan.effective_targets.get(ticker, 0.0) <= 0.0:
                continue
            status = plan.status_by_ticker.get(ticker)
            upper_band = status.upper_band if status is not None else 100.0
            current_target = max(
                plan.effective_targets[ticker], achieved_allocation.get(ticker, 0.0)
            )
            headroom = upper_band - current_target
            if headroom > _BAND_RETARGET_TOLERANCE:
                recipient_headroom[ticker] = headroom

        total_headroom = sum(recipient_headroom.values())
        if total_headroom <= _BAND_RETARGET_TOLERANCE:
            return plan

        transferable_pct = min(
            common_cash / portfolio_value * 100.0,
            total_reducible,
            total_headroom,
        )
        if transferable_pct <= _BAND_RETARGET_TOLERANCE:
            return plan

        adjusted_targets = dict(plan.effective_targets)
        donor_scale = transferable_pct / total_reducible
        for ticker, gap in reducible_targets.items():
            adjusted_targets[ticker] -= gap * donor_scale

        recipient_scale = transferable_pct / total_headroom
        for ticker, headroom in recipient_headroom.items():
            adjusted_targets[ticker] += headroom * recipient_scale

        logger.debug(
            "Retargeting {:.4f}% of band slack into fractional assets",
            transferable_pct,
        )
        return replace(plan, effective_targets=adjusted_targets)

    def _execute_rebalance_plan(
        self,
        plan: RebalancePlan,
        *,
        original_targets,
        verbose,
        objective,
        band_mode,
    ):
        balanced_portfolio, new_units, prices, cost, exchange_history = (
            rebalancing_helper.rebalance(
                self,
                plan.effective_targets,
                sellable_tickers=plan.sellable_tickers,
                band_limits=plan.band_limits,
                locked_tickers=plan.locked_tickers,
                forced_trades=plan.forced_trades,
                objective=objective,
            )
        )

        if band_mode:
            adjusted_plan = self._retarget_fractional_band_slack(
                plan, balanced_portfolio
            )
            if adjusted_plan is not plan:
                plan = adjusted_plan
                balanced_portfolio, new_units, prices, cost, exchange_history = (
                    rebalancing_helper.rebalance(
                        self,
                        plan.effective_targets,
                        sellable_tickers=plan.sellable_tickers,
                        band_limits=plan.band_limits,
                        locked_tickers=plan.locked_tickers,
                        forced_trades=plan.forced_trades,
                        objective=objective,
                    )
                )
            new_allocation = cash_inclusive_allocation(balanced_portfolio)
            if verbose:
                render_band_rebalance_table(
                    balanced_portfolio,
                    new_units,
                    prices,
                    cost,
                    exchange_history,
                    new_allocation,
                    original_targets,
                    plan,
                )

            self.__dict__.update(balanced_portfolio.__dict__)
            logger.info("Band rebalancing complete")
            return (new_units, prices, exchange_history)

        old_allocation = self.asset_allocation()
        new_allocation = balanced_portfolio.asset_allocation()
        target_allocation_np = self._validate_target_total(plan.effective_targets)
        largest_discrepancy = max(
            abs(
                target_allocation_np - np.fromiter(new_allocation.values(), dtype=float)
            )
        )

        if verbose:
            self._render_rebalance_table(
                balanced_portfolio,
                new_units,
                prices,
                cost,
                exchange_history,
                old_allocation,
                new_allocation,
                original_targets,
                largest_discrepancy,
            )

        self.__dict__.update(balanced_portfolio.__dict__)
        logger.info(
            "Rebalancing complete (largest discrepancy: {:.2f}%)",
            largest_discrepancy,
        )
        return (new_units, prices, exchange_history, largest_discrepancy)

    def rebalance(self, target_allocation, verbose=False, objective="relative-l1"):
        """
        Rebalances the portfolio using the specified target allocation, the portfolio's current allocation,
        and the available cash.

        Args:
            target_allocation (Dict[str, float]): Target asset allocation of the portfolio (in %). The keys of the dictionary are the tickers of the assets.
            verbose (bool, optional): Verbosity flag. Default is False.
            objective (str, optional): Optimizer objective. Default is ``relative-l1``.

        Returns:
            (tuple): tuple containing:
                * new_units (Dict[str, int]): Units of each asset to buy. The keys of the dictionary are the tickers of the assets.
                * prices (Dict[str, [float, str]]): The keys of the dictionary are the tickers of the assets. Each value of the dictionary is a 2-entry list. The first entry is the price of the asset during the rebalancing computation. The second entry is the currency of the asset.
                * exchange_rates (Dict[str, float]): The keys of the dictionary are currencies. Each value is the exchange rate to USD during the rebalancing computation.
                * max_diff (float): Largest difference between target allocation and optimized asset allocation.
        """

        logger.info("Rebalancing portfolio ({} assets)", len(self._assets))
        try:
            plan = build_rebalance_plan(self, target_allocation)
        except ValueError as err:
            raise Exception(
                "'target_allocation not compatible with the assets of the portfolio."
            ) from err

        self._validate_target_total(plan.effective_targets)
        return self._execute_rebalance_plan(
            plan,
            original_targets=plan.effective_targets,
            verbose=verbose,
            objective=objective,
            band_mode=False,
        )

    def band_rebalance(
        self,
        target_allocation,
        statuses,
        verbose=False,
        lock_non_triggered=True,
        objective="relative-l1",
        plan=None,
        momentum_scores=None,
    ):
        """Rebalance using band-aware targets derived from band check results.

        Target-zero assets are forced to wind down, positive-target new positions
        aim for their configured target, triggered assets start at their tolerance
        midpoint, and non-triggered owned assets are frozen by default. Band checks
        and frozen allocations use the cash-inclusive portfolio value after any
        cash insertion or withdrawal has been represented in the portfolio.

        Args:
            target_allocation (Dict[str, float]): Original target allocation (in %). Must
                cover every asset in the portfolio.
            statuses (list[BandStatus]): Band check results from :func:`.check_bands`.
            verbose (bool, optional): Print a rich trade table. Default is False.
            lock_non_triggered (bool, optional): When True, non-triggered assets are
                completely frozen — no buys or sells. Only triggered assets, new
                positions, and wind-down positions are traded. Default is True.
            objective (str, optional): Optimizer objective. Default is ``relative-l1``.

        Returns:
            (tuple): tuple containing:
                * new_units (Dict[str, int | float]): Delta units to trade per ticker.
                * prices (Dict[str, [float, str]]): Price and currency per ticker.
                * exchange_history (list): Currency conversions required before trading.
        """
        logger.info("Band rebalancing portfolio ({} assets)", len(self._assets))
        if plan is None:
            plan = build_band_rebalance_plan(
                self,
                target_allocation,
                statuses,
                lock_non_triggered=lock_non_triggered,
                momentum_scores=momentum_scores,
            )

        return self._execute_rebalance_plan(
            plan,
            original_targets=target_allocation,
            verbose=verbose,
            objective=objective,
            band_mode=True,
        )

    def _sell_everything(self):
        """
        Sells all assets in the portfolio and converts them to cash.
        """

        for ticker, asset in self._assets.items():
            self.buy_asset(ticker, -asset.quantity)

    def _combine_cash(self, currency=None):
        """
        Converts cash in portfolio to one currency.

        Args:
            currency (str, optional) If specified, it is the currency to which convert all cash. If None, it is set to `_common_currency`.
        """

        if currency is None:
            currency = self._common_currency

        cash_vals = list(
            self.cash.values()
        )  # needed since cash dict might increase in size
        for cash in cash_vals:
            if cash.currency == currency or cash.amount == 0:
                continue

            from_amount = cash.amount
            to_amount = cash.exchange_rate(currency) * from_amount
            fee = abs(to_amount) * self._conversion_cost
            self.add_cash(to_amount - fee, currency)
            self.add_cash(-from_amount, cash.currency)

    def _smart_exchange(self, currency_amount):
        """
        Performs currency exchange between Portfolio's different sources of cash based on amount required per currency.

        Args:
            currency_amount (Dict[str, float]): Amount needed per currency. The keys of the dictionary are the currency.

        Returns:
            List[tuple]: tuple containing:
                    *  from_amount (float): Amount exchanged from currency indicated by `from_currency`
                    *  from_currency (str): Currency from which to perform the exchange
                    *  to_amount (float): Amount exchanged to currency indicated by `to_currency`
                    *  to_currency (str): Currency to which to perform the exchange
                    *  rate (float): Currency exchange rate from `from_currency` to `to_currency`
        """

        # first, compute amount we have to convert to and amount we have for conversion

        to_fund = {}
        available = copy.deepcopy(self.cash)
        for currency in currency_amount:
            if currency not in self.cash:
                available[currency] = Cash(0.00, currency)

            shortfall = currency_amount[currency] - available[currency].amount

            if shortfall > 0:
                to_fund[currency] = Cash(shortfall, currency)
                del available[currency]  # no extra cash available for conversion
            else:
                # no conversion will be necessary
                available[currency].amount -= currency_amount[currency]

        # perform currency exchange
        exchange_history = []
        for to_cash in to_fund.values():
            single_source_sufficient = False
            # Try converting one shot if possible
            for from_cash in available.values():
                if from_cash.amount_in(to_cash.currency) >= to_cash.amount:
                    # perform conversion
                    self.exchange_currency(
                        to_currency=to_cash.currency,
                        from_currency=from_cash.currency,
                        to_amount=to_cash.amount,
                    )

                    # update amount we have to convert to or amount we have for conversion
                    amt = to_cash.amount_in(from_cash.currency)

                    rate = from_cash.exchange_rate(to_cash.currency)
                    exchange_history.append(
                        (
                            amt,
                            from_cash.currency,
                            to_cash.amount,
                            to_cash.currency,
                            rate,
                        )
                    )

                    from_cash.amount -= amt
                    to_cash.amount = 0.00

                    # move to next 'to_cash'
                    single_source_sufficient = True
                    break

            # If we reached here,
            # it means we couldn't perform one currency exchange to meet our 'to_cash'
            # So we'll just convert whatever we can
            if not single_source_sufficient:
                for from_cash in available.values():
                    if from_cash.amount_in(to_cash.currency) >= to_cash.amount:
                        # perform conversion
                        self.exchange_currency(
                            to_currency=to_cash.currency,
                            from_currency=from_cash.currency,
                            to_amount=to_cash.amount,
                        )

                        amt = to_cash.amount_in(from_cash.currency)
                        rate = from_cash.exchange_rate(to_cash.currency)
                        exchange_history.append(
                            (
                                amt,
                                from_cash.currency,
                                to_cash.amount,
                                to_cash.currency,
                                rate,
                            )
                        )

                        # update amount we have to convert to and amount we have for conversion
                        from_cash.amount -= amt
                        to_cash.amount = 0.00
                    else:
                        self.exchange_currency(
                            to_currency=to_cash.currency,
                            from_currency=from_cash.currency,
                            from_amount=from_cash.amount,
                        )
                        amt = from_cash.amount_in(to_cash.currency)

                        rate = from_cash.exchange_rate(to_cash.currency)
                        exchange_history.append(
                            (
                                from_cash.amount,
                                from_cash.currency,
                                amt,
                                to_cash.currency,
                                rate,
                            )
                        )

                        # update amount we have to convert to and amount we have for conversion
                        to_cash.amount -= amt
                        from_cash.amount = 0.00

        return exchange_history

    def __str__(self):
        """
        Return formatted string of entire portfolio.
        """
        result = [""]

        result.append("Assets")
        for asset in self.assets.values():
            result.append(str(asset))

        result.append("")
        result.append("Cash")
        for cash in self.cash.values():
            result.append(str(cash))

        result.append("")
        result.append("Value")
        result.append(
            f"{self._common_currency} 1 {self.value(self._common_currency):.2f}"
        )

        return "\n".join(result)
