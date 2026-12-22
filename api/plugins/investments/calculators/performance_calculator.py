"""
Performance Calculator

This module implements performance calculation algorithms for investment portfolios.
It provides methods to calculate total return, unrealized gains, and realized gains
using inception-to-date calculations for the MVP.

The calculator follows the design specification for performance metrics and
integrates with the existing holding and transaction data structures.
"""

from typing import List, Optional, Tuple
from decimal import Decimal
from datetime import date

from ..models import InvestmentHolding, InvestmentTransaction, TransactionType


class PerformanceCalculator:
    """
    Calculator for investment performance metrics.

    This class provides methods to calculate various performance metrics
    for investment portfolios, including total return, unrealized gains,
    and realized gains using inception-to-date calculations.
    """

    def calculate_total_return(
        self,
        holdings: List[InvestmentHolding],
        transactions: List[InvestmentTransaction]
    ) -> Decimal:
        """
        Calculate total return percentage for a portfolio (inception-to-date only).

        Formula: (unrealized gain + realized gains + dividends)
                 / (cost of what is held + cost of what was sold) * 100

        Works the same whether a holding was built from BUY transactions or imported
        from a statement with no transactions.

        Args:
            holdings: List of portfolio holdings
            transactions: List of portfolio transactions

        Returns:
            Total return percentage (can be negative for losses)

        Note:
            Returns 0 if no cost basis can be determined
        """
        gain, invested = self.return_components(holdings, transactions)
        if invested <= 0:
            return Decimal('0')  # No cost basis to calculate return against
        return gain / invested * Decimal('100')

    def return_components(
        self,
        holdings: List[InvestmentHolding],
        transactions: List[InvestmentTransaction]
    ) -> Tuple[Decimal, Decimal]:
        """
        The gain and the money invested behind a total return.

        Kept separate so returns over several portfolios can be combined by adding
        both parts before dividing.
        """
        # What is still held: its value now against what was paid for it
        open_holdings = [h for h in holdings if not h.is_closed and h.quantity > 0]
        gain = sum((h.current_value - Decimal(str(h.cost_basis)) for h in open_holdings), Decimal('0'))
        invested = sum((Decimal(str(h.cost_basis)) for h in open_holdings), Decimal('0'))

        for transaction in transactions:
            if transaction.transaction_type == TransactionType.SELL:
                # A sale with no recorded gain (no known cost) is left out on both sides
                if transaction.realized_gain is None:
                    continue
                realized = Decimal(str(transaction.realized_gain))
                if transaction.quantity and transaction.price_per_share:
                    gross = Decimal(str(transaction.quantity)) * Decimal(str(transaction.price_per_share))
                else:
                    gross = Decimal(str(transaction.total_amount))
                gain += realized
                # The cost of the shares sold: net proceeds less the gain
                invested += gross - Decimal(str(transaction.fees or 0)) - realized
            elif transaction.transaction_type == TransactionType.DIVIDEND:
                gain += Decimal(str(transaction.total_amount))

        return gain, invested

    def calculate_unrealized_gains(self, holdings: List[InvestmentHolding]) -> Decimal:
        """
        Calculate total unrealized gains for a portfolio.

        Unrealized gain = (Current Value - Cost Basis) for all open holdings

        Args:
            holdings: List of portfolio holdings

        Returns:
            Total unrealized gains (can be negative for losses)
        """
        return sum(
            (h.current_value - Decimal(str(h.cost_basis))
             for h in holdings if not h.is_closed and h.quantity > 0),
            Decimal('0')
        )

    def calculate_realized_gains(self, transactions: List[InvestmentTransaction]) -> Decimal:
        """
        Calculate total realized gains from all sell transactions.

        Args:
            transactions: List of portfolio transactions

        Returns:
            Total realized gains (can be negative for losses)
        """
        total_realized_gains = Decimal('0')

        for transaction in transactions:
            if transaction.transaction_type == TransactionType.SELL and transaction.realized_gain is not None:
                total_realized_gains += Decimal(str(transaction.realized_gain))

        return total_realized_gains

    def calculate_total_value(self, holdings: List[InvestmentHolding]) -> Decimal:
        """
        Calculate total current value of all holdings in a portfolio.

        Args:
            holdings: List of portfolio holdings

        Returns:
            Total portfolio value
        """
        return sum(
            (h.current_value for h in holdings if not h.is_closed and h.quantity > 0),
            Decimal('0')
        )

    def calculate_total_cost(self, holdings: List[InvestmentHolding]) -> Decimal:
        """
        Cost basis of what is currently held, so that value minus cost is the
        unrealized gain.

        Args:
            holdings: List of portfolio holdings

        Returns:
            Total cost basis of the open holdings
        """
        return sum(
            (Decimal(str(h.cost_basis)) for h in holdings if not h.is_closed and h.quantity > 0),
            Decimal('0')
        )

    def calculate_dividend_income(
        self,
        transactions: List[InvestmentTransaction],
        start_date: Optional[date] = None,
        end_date: Optional[date] = None
    ) -> Decimal:
        """
        Calculate total dividend income for a specified period.

        Args:
            transactions: List of portfolio transactions
            start_date: Start date for dividend calculation (inclusive)
            end_date: End date for dividend calculation (inclusive)

        Returns:
            Total dividend income for the period
        """
        total_dividends = Decimal('0')

        for transaction in transactions:
            if transaction.transaction_type == TransactionType.DIVIDEND:
                # Check date range if specified
                if start_date and transaction.transaction_date < start_date:
                    continue
                if end_date and transaction.transaction_date > end_date:
                    continue

                total_dividends += Decimal(str(transaction.total_amount))

        return total_dividends