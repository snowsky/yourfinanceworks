"""
Investment Management API Router

This module defines the FastAPI router for investment management endpoints.
All routes are protected by commercial license requirements and tenant isolation.
Comprehensive error handling ensures consistent error responses across all endpoints.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query, File, UploadFile, Path
from fastapi.responses import JSONResponse, Response
from typing import List, Optional
from sqlalchemy.orm import Session
from pydantic import ValidationError as PydanticValidationError

# Import core dependencies
from core.models.database import get_db
from core.routers.auth import get_current_user
from core.models.models import MasterUser
from core.utils.feature_gate import require_feature
from core.utils.rbac import require_admin, require_non_viewer
from core.exceptions.base import (
    BaseApplicationError, BusinessRuleError, ConflictError as CoreConflictError,
    DuplicateError as CoreDuplicateError, ForbiddenError as CoreForbiddenError,
    InsufficientFundsError as CoreInsufficientFundsError, NotFoundError as CoreNotFoundError,
    ValidationError as CoreValidationError,
)

# Import schemas
from .schemas import (
    PortfolioCreate, PortfolioUpdate, PortfolioResponse,
    HoldingCreate, HoldingUpdate, HoldingResponse, PriceUpdate,
    BuyTransactionCreate, SellTransactionCreate, DividendTransactionCreate,
    OtherTransactionCreate, TransactionResponse,
    PerformanceMetrics, AssetAllocation, DividendSummary, TaxExport,
    DateRangeQuery, TaxYearQuery, ErrorResponse, RebalanceReport,
    FileAttachmentResponse, FileAttachmentDetailResponse, PortfolioWithAttachmentResponse,
    # Cross-portfolio analysis schemas
    ConsolidatedHoldingsResponse, OverlapAnalysis, StockComparison,
    ExposureReport, MonthlyPerformanceComparison, CrossPortfolioSummary
)

# Import models for enums
from .models import FileAttachment, InvestmentPortfolio, PortfolioType

# Import services
from .services.portfolio_service import PortfolioService
from .services.holdings_service import HoldingsService
from .services.transaction_service import TransactionService
from .services.analytics_service import AnalyticsService
from .services.rebalance_service import RebalanceService
from .services.portfolio_import_service import PortfolioImportService
from .services.cross_portfolio_service import CrossPortfolioService
from .services.community_sentiment_service import CommunitySentimentService


# Import error handling
from .exceptions import (
    InvestmentError, ValidationError, TenantAccessError, ResourceNotFoundError,
    ConflictError, DuplicateTransactionError, FileValidationError, FileStorageError,
    FileUploadError, ExtractionError, CloudStorageError
)
from .error_handlers import (
    handle_investment_error, handle_pydantic_validation_error,
    handle_sqlalchemy_error, handle_generic_exception,
    raise_not_found_error, raise_tenant_access_error
)
from .validation import (
    PortfolioValidator, HoldingValidator, TransactionValidator,
    DuplicateTransactionDetector
)

# Import validation middleware
from .middleware import (
    ValidationMiddleware, RequestValidationMiddleware,
    validate_portfolio_id_param, validate_holding_id_param,
    validate_transaction_id_param, validate_tax_year_param,
    validate_date_range_params, validate_pagination_params
)

# Investment router
investment_router = APIRouter()

# Setup logging
logger = logging.getLogger(__name__)


def _translate(exc: Exception, action: str) -> Exception:
    """Turn whatever a handler caught into the error the caller should see.

    Services raise the application's own errors (not found, invalid input, ...); those
    keep their meaning and message instead of all becoming a 500.  Anything unexpected is
    logged here and reported with a generic message, so internal details never reach the
    caller.
    """
    if isinstance(exc, (HTTPException, InvestmentError, PydanticValidationError)):
        return exc
    if isinstance(exc, CoreNotFoundError):
        return ResourceNotFoundError(str(exc))
    if isinstance(exc, CoreForbiddenError):
        return TenantAccessError(str(exc))
    if isinstance(exc, (CoreConflictError, CoreDuplicateError)):
        return ConflictError(str(exc))
    if isinstance(exc, (CoreValidationError, BusinessRuleError, CoreInsufficientFundsError)):
        return ValidationError(str(exc))
    if isinstance(exc, BaseApplicationError):
        logger.error("%s: %s", action, exc, exc_info=exc)
        return InvestmentError(action)
    logger.error("%s: %s", action, exc, exc_info=exc)
    return InvestmentError(action)

# Note: Exception handlers are handled at the application level, not router level
# Individual endpoints will handle errors using try/catch blocks and return appropriate responses

# Placeholder endpoints - will be implemented in later tasks
@investment_router.get("/health")
async def health_check():
    """Health check endpoint for investment plugin"""
    return {"status": "ok", "plugin": "investment-management", "version": "1.0.0"}

# Portfolio endpoints
@investment_router.post("/portfolios", response_model=PortfolioWithAttachmentResponse, status_code=status.HTTP_201_CREATED)
async def create_portfolio(
    portfolio: PortfolioCreate,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create a new investment portfolio.

    Returns the created portfolio and a null attachment placeholder.
    File attachments should be uploaded via the separate holdings-files endpoint.

    Requirements: 1.1, 1.2, 1.3, 1.4, 1.5
    """
    require_non_viewer(current_user, "create portfolios")
    try:
        # Create portfolio
        service = PortfolioService(db)
        created_portfolio = service.create_portfolio(
            tenant_id=current_user.tenant_id,
            portfolio_data=portfolio
        )

        portfolio_response = PortfolioResponse.model_validate(created_portfolio)

        return PortfolioWithAttachmentResponse(
            portfolio=portfolio_response,
            attachment=None
        )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to create portfolio")

@investment_router.get("/portfolios")
async def get_portfolios(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    include_archived: bool = False,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    search: Optional[str] = Query(None),
    portfolio_type: Optional[str] = Query(None),
    label: Optional[str] = Query(None)
):
    """Get all portfolios for the current tenant with pagination and filtering"""
    try:
        service = PortfolioService(db)
        portfolios_with_summaries, total = service.get_portfolios_paginated(
            tenant_id=current_user.tenant_id,
            include_archived=include_archived,
            skip=skip,
            limit=limit,
            search=search,
            portfolio_type=portfolio_type,
            label=label
        )
        
        items = []
        for p, s in portfolios_with_summaries:
            pr = PortfolioResponse.model_validate(p)
            pr.total_value = s.get('total_value', 0)
            pr.holdings_count = s.get('holdings_count', 0)
            pr.total_cost = s.get('total_cost_basis', 0)
            items.append(pr)

        return {
            "items": items,
            "total": total
        }
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve portfolios")

@investment_router.get("/portfolios/deleted")
async def get_deleted_portfolios(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100)
):
    """Get all deleted (archived) portfolios for the current tenant"""
    try:
        service = PortfolioService(db)
        portfolios, total = service.get_deleted_portfolios(
            tenant_id=current_user.tenant_id,
            skip=skip,
            limit=limit
        )
        return {
            "items": [PortfolioResponse.model_validate(p) for p in portfolios],
            "total": total
        }
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve deleted portfolios")

@investment_router.post("/portfolios/recycle-bin/empty", response_model=int)
async def empty_recycle_bin(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Permanently delete all archived portfolios for a tenant"""
    require_admin(current_user, "empty the recycle bin")
    try:
        service = PortfolioService(db)
        count = service.empty_recycle_bin(tenant_id=current_user.tenant_id)
        return count
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to empty recycle bin")

@investment_router.get("/portfolios/{portfolio_id}", response_model=PortfolioResponse)
async def get_portfolio(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a specific portfolio"""
    try:
        service = PortfolioService(db)

        # Validate tenant access
        if not service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        portfolio, summary = service.get_portfolio_with_summary(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )
        if not portfolio:
            raise_not_found_error("Portfolio", portfolio_id)

        # Add summary fields to portfolio response
        portfolio_response = PortfolioResponse.model_validate(portfolio)
        portfolio_response.total_value = summary.get('total_value', 0)
        portfolio_response.holdings_count = summary.get('holdings_count', 0)
        portfolio_response.total_cost = summary.get('total_cost_basis', 0)

        return portfolio_response
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve portfolio")

@investment_router.put("/portfolios/{portfolio_id}", response_model=PortfolioResponse)
async def update_portfolio(
    portfolio: PortfolioUpdate,
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update a portfolio"""
    require_non_viewer(current_user, "change portfolios")
    try:
        service = PortfolioService(db)

        # Validate tenant access
        if not service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        updated_portfolio = service.update_portfolio(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id,
            updates=portfolio
        )
        if not updated_portfolio:
            raise_not_found_error("Portfolio", portfolio_id)

        return PortfolioResponse.model_validate(updated_portfolio)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to update portfolio")

@investment_router.delete("/portfolios/{portfolio_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_portfolio(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a portfolio (only if no holdings)"""
    require_non_viewer(current_user, "delete portfolios")
    try:
        service = PortfolioService(db)

        # Validate tenant access
        if not service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        success = service.delete_portfolio(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )
        if not success:
            raise_not_found_error("Portfolio", portfolio_id)

        return None
    except Exception as e:
        raise _translate(e, "Failed to delete portfolio")

@investment_router.post("/portfolios/{portfolio_id}/restore", response_model=bool)
async def restore_portfolio(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Restore a deleted (archived) portfolio"""
    require_non_viewer(current_user, "restore portfolios")
    try:
        service = PortfolioService(db)
        success = service.restore_portfolio(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )
        if not success:
            raise_not_found_error("Portfolio", portfolio_id)
        return success
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to restore portfolio")

@investment_router.delete("/portfolios/{portfolio_id}/permanent", response_model=bool)
async def permanent_delete_portfolio(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Permanently delete a portfolio"""
    require_admin(current_user, "permanently delete portfolios")
    try:
        service = PortfolioService(db)
        success = service.permanently_delete_portfolio(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )
        if not success:
            raise_not_found_error("Portfolio", portfolio_id)
        return success
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to permanently delete portfolio")

# Holdings endpoints
@investment_router.post("/portfolios/{portfolio_id}/holdings", response_model=HoldingResponse, status_code=status.HTTP_201_CREATED)
async def create_holding(
    holding: HoldingCreate,
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new holding in a portfolio"""
    require_non_viewer(current_user, "add holdings")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        holdings_service = HoldingsService(db)
        created_holding = holdings_service.create_holding(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            holding_data=holding
        )
        return HoldingResponse.model_validate(created_holding)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to create holding")

@investment_router.get("/portfolios/{portfolio_id}/holdings", response_model=List[HoldingResponse])
async def get_holdings(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    include_closed: bool = False
):
    """Get all holdings for a portfolio"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        holdings_service = HoldingsService(db)
        holdings = holdings_service.get_holdings(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            include_closed=include_closed
        )
        return [HoldingResponse.model_validate(h) for h in holdings]
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve holdings")

# Static holdings routes must come BEFORE parameterized /holdings/{holding_id} routes
# to prevent FastAPI from matching e.g. "price-status" as a holding_id integer.
@investment_router.post("/holdings/update-prices")
async def update_all_prices(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update market prices for all holdings in the tenant's portfolios"""
    require_non_viewer(current_user, "update prices")
    try:
        from .services.market_data_service import MarketDataService
        
        market_data_service = MarketDataService(db)
        result = await market_data_service.update_all_holdings_prices(current_user.tenant_id)
        
        return {
            "message": "Price update completed",
            "success": result.get("success", 0),
            "failed": result.get("failed", 0),
            "total": result.get("total", 0)
        }
    except Exception as e:
        raise _translate(e, "Failed to update prices")

@investment_router.get("/holdings/price-status")
async def get_price_status(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get status of price updates for holdings"""
    try:
        from .services.market_data_service import MarketDataService
        
        market_data_service = MarketDataService(db)
        status = market_data_service.get_price_update_status(current_user.tenant_id)
        
        return status
    except Exception as e:
        raise _translate(e, "Failed to get price status")

@investment_router.get("/holdings/{holding_id}", response_model=HoldingResponse)
async def get_holding(
    holding_id: int = Depends(validate_holding_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a specific holding"""
    try:
        holdings_service = HoldingsService(db)
        holding = holdings_service.get_holding(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id
        )
        if not holding:
            raise_not_found_error("Holding", holding_id)

        return HoldingResponse.model_validate(holding)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve holding")

@investment_router.put("/holdings/{holding_id}", response_model=HoldingResponse)
async def update_holding(
    holding: HoldingUpdate,
    holding_id: int = Depends(validate_holding_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update a holding"""
    require_non_viewer(current_user, "change holdings")
    try:
        holdings_service = HoldingsService(db)

        # Get existing holding to validate tenant access
        existing_holding = holdings_service.get_holding(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id
        )
        if not existing_holding:
            raise_not_found_error("Holding", holding_id)

        updated_holding = holdings_service.update_holding(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id,
            holding_data=holding
        )
        if not updated_holding:
            raise_not_found_error("Holding", holding_id)

        return HoldingResponse.model_validate(updated_holding)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to update holding")

@investment_router.patch("/holdings/{holding_id}/price", response_model=HoldingResponse)
@investment_router.put("/holdings/{holding_id}/price", response_model=HoldingResponse)
async def update_holding_price(
    price_update: PriceUpdate,
    holding_id: int = Depends(validate_holding_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update the current price of a holding"""
    require_non_viewer(current_user, "change holdings")
    try:
        holdings_service = HoldingsService(db)

        # Get existing holding to validate tenant access
        existing_holding = holdings_service.get_holding(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id
        )
        if not existing_holding:
            raise_not_found_error("Holding", holding_id)

        updated_holding = holdings_service.update_price(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id,
            price=price_update.current_price
        )
        if not updated_holding:
            raise_not_found_error("Holding", holding_id)

        return HoldingResponse.model_validate(updated_holding)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to update holding price")


@investment_router.delete("/holdings/{holding_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_holding(
    holding_id: int = Depends(validate_holding_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a holding permanently"""
    require_non_viewer(current_user, "delete holdings")
    try:
        service = HoldingsService(db)
        success = service.delete_holding(
            tenant_id=current_user.tenant_id,
            holding_id=holding_id
        )
        if not success:
            raise_not_found_error("Holding", holding_id)

        return None
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to delete holding")

# Transaction endpoints
@investment_router.post("/portfolios/{portfolio_id}/transactions", response_model=TransactionResponse, status_code=status.HTTP_201_CREATED)
async def create_transaction(
    transaction: dict,
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Record a transaction (buy, sell, dividend, interest, fee, transfer, contribution)"""
    require_non_viewer(current_user, "record transactions")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        # Check for duplicate transactions
        duplicate_detector = DuplicateTransactionDetector(db)
        duplicate_detector.check_for_duplicate(portfolio_id, current_user.tenant_id, transaction)

        transaction_service = TransactionService(db)
        created_transaction = transaction_service.record_transaction(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            transaction_data=transaction
        )
        return created_transaction
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to create transaction")

@investment_router.get("/portfolios/{portfolio_id}/transactions", response_model=List[TransactionResponse])
async def get_transactions(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    date_range: tuple = Depends(validate_date_range_params)
):
    """Get transactions for a portfolio with optional date filtering"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        start_date, end_date = date_range

        transaction_service = TransactionService(db)
        transactions = transaction_service.get_transactions(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            start_date=start_date,
            end_date=end_date
        )

        return [TransactionResponse.model_validate(t) for t in transactions]
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve transactions")

@investment_router.get("/transactions/{transaction_id}", response_model=TransactionResponse)
async def get_transaction(
    transaction_id: int = Depends(validate_transaction_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a specific transaction"""
    try:
        # The service looks the transaction up inside this organization, so another
        # organization's transaction is simply "not found".
        return TransactionService(db).get_transaction(current_user.tenant_id, transaction_id)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve transaction")

# Analytics endpoints
@investment_router.get("/portfolios/{portfolio_id}/performance", response_model=PerformanceMetrics)
async def get_portfolio_performance(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get portfolio performance metrics (inception-to-date)"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        performance = analytics_service.calculate_portfolio_performance(current_user.tenant_id, portfolio_id)
        return performance
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate performance")

@investment_router.get("/portfolios/{portfolio_id}/allocation", response_model=AssetAllocation)
async def get_asset_allocation(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get asset allocation analysis"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        allocation = analytics_service.calculate_asset_allocation(current_user.tenant_id, portfolio_id)
        return allocation
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate asset allocation")

@investment_router.get("/portfolios/{portfolio_id}/dividends", response_model=DividendSummary)
async def get_dividend_summary(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    date_range: tuple = Depends(validate_date_range_params)
):
    """Get dividend summary for a time period"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        start_date, end_date = date_range

        analytics_service = AnalyticsService(db)
        dividend_summary = analytics_service.calculate_dividend_income(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            start_date=start_date,
            end_date=end_date
        )
        return dividend_summary
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate dividend summary")

@investment_router.get("/portfolios/{portfolio_id}/rebalance", response_model=RebalanceReport)
async def get_rebalance_report(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get asset rebalancing analysis and recommendations"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        rebalance_service = RebalanceService(db)
        report = rebalance_service.generate_rebalance_report(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )

        if report is None:
            # Could be portfolio not found or no targets set
            # If access validated, it means no targets
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                content={"detail": "No target allocations set for this portfolio. Please set targets first."}
            )

        return report
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to generate rebalance report")

@investment_router.get("/portfolios/{portfolio_id}/dividends/yields")
async def get_dividend_yields(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    period_months: int = Query(12, ge=1, le=60, description="Number of months to calculate yield over"),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get dividend yields for all holdings in a portfolio"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        dividend_yields = analytics_service.calculate_dividend_yield_by_holding(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            period_months=period_months
        )

        return {
            "portfolio_id": portfolio_id,
            "period_months": period_months,
            "dividend_yields": dividend_yields
        }
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate dividend yields")

@investment_router.get("/portfolios/{portfolio_id}/dividends/frequency")
async def get_dividend_frequency_analysis(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    lookback_months: int = Query(24, ge=6, le=60, description="Number of months to analyze"),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get dividend payment frequency analysis for holdings"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        frequency_analysis = analytics_service.get_dividend_frequency_analysis(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            lookback_months=lookback_months
        )

        return {
            "portfolio_id": portfolio_id,
            "lookback_months": lookback_months,
            "frequency_analysis": frequency_analysis
        }
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to analyze dividend frequency")

@investment_router.get("/portfolios/{portfolio_id}/dividends/forecast")
async def get_dividend_forecast(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    forecast_months: int = Query(12, ge=1, le=36, description="Number of months to forecast"),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get dividend income forecast based on historical patterns"""
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        forecast = analytics_service.forecast_dividend_income(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            forecast_months=forecast_months
        )

        return {
            "portfolio_id": portfolio_id,
            **forecast
        }
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to generate dividend forecast")

@investment_router.get("/portfolios/{portfolio_id}/tax-export", response_model=TaxExport)
async def export_tax_data(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    tax_year: int = Depends(validate_tax_year_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Export tax data for a specific year"""
    require_non_viewer(current_user, "export tax data")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        return analytics_service.get_tax_summary(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            tax_year=tax_year
        )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to export tax data")

# Portfolio data export endpoints (separate from tax export)
@investment_router.get("/portfolios/{portfolio_id}/export")
async def export_portfolio_data(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    format: str = "json",
    include_performance: bool = True,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Export complete portfolio data for backup/migration purposes"""
    require_non_viewer(current_user, "export portfolio data")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        export_data = analytics_service.export_portfolio_data(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            format=format,
            include_performance=include_performance
        )

        # Return appropriate content type based on format
        if format.lower() == "csv":
            from fastapi.responses import Response
            return Response(
                content=export_data,
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename=portfolio_{portfolio_id}_export.csv"}
            )
        else:
            from fastapi.responses import Response
            return Response(
                content=export_data,
                media_type="application/json",
                headers={"Content-Disposition": f"attachment; filename=portfolio_{portfolio_id}_export.json"}
            )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to export portfolio data")

@investment_router.get("/portfolios/{portfolio_id}/export/transactions")
async def export_transactions_csv(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Export transactions to CSV format for spreadsheet analysis"""
    require_non_viewer(current_user, "export transactions")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        csv_data = analytics_service.export_transactions_csv(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )

        from fastapi.responses import Response
        return Response(
            content=csv_data,
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=portfolio_{portfolio_id}_transactions.csv"}
        )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to export transactions")

@investment_router.get("/portfolios/{portfolio_id}/export/holdings")
async def export_holdings_csv(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Export holdings to CSV format for spreadsheet analysis"""
    require_non_viewer(current_user, "export holdings")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        csv_data = analytics_service.export_holdings_csv(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )

        from fastapi.responses import Response
        return Response(
            content=csv_data,
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=portfolio_{portfolio_id}_holdings.csv"}
        )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to export holdings")

@investment_router.get("/portfolios/{portfolio_id}/backup")
async def get_portfolio_backup_data(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get complete portfolio data for backup purposes"""
    require_non_viewer(current_user, "back up portfolios")
    try:
        # Validate portfolio access first
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        analytics_service = AnalyticsService(db)
        backup_data = analytics_service.get_portfolio_backup_data(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )

        return backup_data
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get portfolio backup data")

# Business portfolio endpoints for portfolio type filtering
@investment_router.get("/portfolios/by-type/{portfolio_type}", response_model=List[PortfolioResponse])
async def get_portfolios_by_type(
    portfolio_type: PortfolioType,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    include_archived: bool = False
):
    """Get portfolios filtered by type (TAXABLE, RETIREMENT, BUSINESS)"""
    try:
        service = PortfolioService(db)
        portfolios = service.get_portfolios_by_type(
            tenant_id=current_user.tenant_id,
            portfolio_type=portfolio_type,
            include_archived=include_archived
        )
        return [PortfolioResponse.model_validate(p) for p in portfolios]
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve portfolios by type")

@investment_router.get("/analytics/aggregated", response_model=dict)
async def get_aggregated_analytics(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_type: Optional[PortfolioType] = None
):
    """Get aggregated analytics across portfolios, optionally filtered by type"""
    try:
        analytics_service = AnalyticsService(db)
        aggregated_data = analytics_service.get_aggregated_analytics_by_type(
            tenant_id=current_user.tenant_id,
            portfolio_type=portfolio_type
        )
        return aggregated_data
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate aggregated analytics")

@investment_router.get("/analytics/business-summary", response_model=dict)
async def get_business_analytics_summary(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get analytics summary specifically for business portfolios"""
    try:
        analytics_service = AnalyticsService(db)
        business_data = analytics_service.get_aggregated_analytics_by_type(
            tenant_id=current_user.tenant_id,
            portfolio_type=PortfolioType.BUSINESS
        )
        return business_data
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate business analytics")



@investment_router.get("/portfolios/{portfolio_id}/diversification", response_model=dict)
async def get_diversification_analysis(
    portfolio_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get diversification analysis for a portfolio"""
    try:
        analytics_service = AnalyticsService(db)
        diversification_data = analytics_service.get_diversification_analysis(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )
        return diversification_data
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to calculate diversification analysis")


@investment_router.get("/portfolios/{portfolio_id}/community-sentiment", response_model=dict)
async def get_portfolio_community_sentiment(
    portfolio_id: int = Depends(validate_portfolio_id_param),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    lookback_days: int = Query(7, ge=1, le=30, description="How many recent days to analyze"),
    max_holdings: int = Query(8, ge=1, le=25, description="Maximum holdings to analyze"),
    max_items_per_source: int = Query(5, ge=1, le=10, description="Maximum items to fetch per source and holding"),
):
    """Get public community sentiment research for the largest holdings in a portfolio."""
    require_non_viewer(current_user, "run community research")
    try:
        portfolio_service = PortfolioService(db)
        if not portfolio_service.validate_tenant_access(portfolio_id, current_user.tenant_id):
            raise_not_found_error("Portfolio", portfolio_id)

        portfolio, _summary = portfolio_service.get_portfolio_with_summary(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id,
        )
        holdings_service = HoldingsService(db)
        holdings = holdings_service.get_holdings(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id,
            include_closed=False,
        )

        sentiment_service = CommunitySentimentService()
        return await sentiment_service.build_portfolio_report(
            portfolio_id=portfolio_id,
            portfolio_name=portfolio.name,
            holdings=holdings,
            lookback_days=lookback_days,
            max_holdings=max_holdings,
            max_items_per_source=max_items_per_source,
        )
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to generate community sentiment research")


# File Management Endpoints

@investment_router.post("/portfolios/{portfolio_id}/holdings-files", response_model=List[FileAttachmentResponse], status_code=status.HTTP_201_CREATED)
# @require_feature("investments")  # Temporarily disabled for testing
async def upload_portfolio_files(
    portfolio_id: int = Path(..., description="Portfolio ID"),
    files: Optional[List[UploadFile]] = File(None, description="Holdings files to upload"),
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Upload one or more holdings files to a portfolio.

    Accepts up to 12 PDF or CSV files for holdings import.
    Files are validated, stored in tenant-scoped directories, and enqueued for background processing.
    Returns immediately with file attachment metadata.

    Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 9.5, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    require_non_viewer(current_user, "upload files")
    logger.info(f"Upload holdings files endpoint called with portfolio_id={portfolio_id}, files count={len(files) if files else 0}")

    # Validate files are provided
    if not files or len(files) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one file is required")

    try:
        # Verify portfolio ownership
        portfolio_service = PortfolioService(db)
        portfolio = portfolio_service.get_portfolio(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )
        if not portfolio:
            raise_not_found_error("Portfolio", portfolio_id)

        # Convert UploadFile objects to tuples (file_content, filename, content_type)
        file_tuples = []
        for file in files:
            content = await file.read()
            file_tuples.append((content, file.filename, file.content_type))

        # Upload files using PortfolioImportService
        import_service = PortfolioImportService(db)
        attachments = await import_service.upload_files(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id,
            files=file_tuples,
            user_id=current_user.id,
            user_email=current_user.email
        )

        return [FileAttachmentResponse.model_validate(att) for att in attachments]
    except (FileValidationError, FileStorageError, FileUploadError):
        raise   # keep the specific error, so a bad upload is a 400 and not a 500
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to upload holdings files")


@investment_router.get("/portfolios/{portfolio_id}/holdings-files", response_model=List[FileAttachmentResponse])
# @require_feature("investments")  # Temporarily disabled for testing
async def list_portfolio_files(
    portfolio_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List all file attachments for a portfolio.

    Returns all uploaded files with their current processing status.
    Filters by tenant_id to ensure data isolation.

    Requirements: 10.2, 10.3, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    try:
        # Verify portfolio ownership
        portfolio_service = PortfolioService(db)
        portfolio = portfolio_service.get_portfolio(
            tenant_id=current_user.tenant_id,
            portfolio_id=portfolio_id
        )
        if not portfolio:
            raise_not_found_error("Portfolio", portfolio_id)

        # Get file attachments
        import_service = PortfolioImportService(db)
        attachments = import_service.get_file_attachments(
            portfolio_id=portfolio_id,
            tenant_id=current_user.tenant_id
        )

        return [FileAttachmentResponse.model_validate(att) for att in attachments]
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve file attachments")


@investment_router.get("/holdings-files/{attachment_id}", response_model=FileAttachmentDetailResponse)
# @require_feature("investments")  # Temporarily disabled for testing
async def get_portfolio_file_details(
    attachment_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get details of a specific file attachment.

    Returns attachment metadata and extracted holdings data.
    Verifies tenant ownership before returning data.

    Requirements: 10.3, 10.4, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    try:
        # Get file attachment with tenant verification
        import_service = PortfolioImportService(db)
        attachment = import_service.get_file_attachment(
            attachment_id=attachment_id,
            tenant_id=current_user.tenant_id
        )

        if not attachment:
            raise_not_found_error("File attachment", attachment_id)

        return FileAttachmentDetailResponse.model_validate(attachment)
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve file attachment details")


@investment_router.get("/docvault/import-sources/portfolio-files")
async def list_docvault_portfolio_file_sources(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return portfolio file attachment metadata for DocVault imports.

    This endpoint keeps investment-owned table reads inside the investment
    plugin, while cross-plugin approval is enforced by require_plugin_access()
    on the investments router.
    """
    try:
        attachments = (
            db.query(FileAttachment)
            .join(InvestmentPortfolio, FileAttachment.portfolio_id == InvestmentPortfolio.id)
            .filter(
                FileAttachment.tenant_id == current_user.tenant_id,
                InvestmentPortfolio.is_archived.is_(False),
            )
            .order_by(FileAttachment.created_at.desc())
            .all()
        )

        return [
            {
                "id": attachment.id,
                "portfolio_id": attachment.portfolio_id,
                "original_filename": attachment.original_filename,
                "stored_filename": attachment.stored_filename,
                "file_size": attachment.file_size,
                "file_type": getattr(attachment.file_type, "value", attachment.file_type),
                "local_path": attachment.local_path,
                "cloud_url": attachment.cloud_url,
                "file_hash": attachment.file_hash,
                "created_at": attachment.created_at.isoformat() if attachment.created_at else None,
            }
            for attachment in attachments
        ]
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to retrieve DocVault portfolio import sources")


@investment_router.get("/holdings-files/{attachment_id}/download")
# @require_feature("investments")  # Temporarily disabled for testing
async def download_portfolio_file(
    attachment_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Download the original uploaded file.

    Returns the file with appropriate headers for download.
    Verifies tenant ownership before allowing download.

    Requirements: 10.5, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    try:
        # Download file with tenant verification
        import_service = PortfolioImportService(db)
        file_content, filename, content_type = await import_service.download_file(
            attachment_id=attachment_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
        )

        if file_content is None:
            raise_not_found_error("File attachment", attachment_id)

        # Return file with appropriate headers
        # Keep the stored type (the preview reads it) but never render in our origin.
        from core.utils.download_headers import content_disposition
        headers = {"Content-Disposition": content_disposition(filename), "X-Content-Type-Options": "nosniff"}
        return Response(content=file_content, media_type=content_type, headers=headers)
    except (FileStorageError, FileUploadError):
        raise
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to download file")

@investment_router.post("/holdings-files/{attachment_id}/reprocess", response_model=FileAttachmentDetailResponse)
# @require_feature("investments")  # Temporarily disabled for testing
async def reprocess_portfolio_file(
    attachment_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Reprocess a previously uploaded file.

    Resets the processing status and enqueues a new background task.
    Verifies tenant ownership before allowing reprocessing.

    Requirements: 10.3, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    require_non_viewer(current_user, "reprocess files")
    try:
        # Reprocess file attachment with tenant verification
        import_service = PortfolioImportService(db)
        attachment = await import_service.reprocess_file(
            attachment_id=attachment_id,
            tenant_id=current_user.tenant_id,
            user_email=current_user.email
        )

        return FileAttachmentDetailResponse.model_validate(attachment)
    except (FileStorageError, FileUploadError):
        raise
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to reprocess file")


@investment_router.delete("/holdings-files/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
# @require_feature("investments")  # Temporarily disabled for testing
async def delete_portfolio_file(
    attachment_id: int,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete a file attachment.

    Removes the file from both local and cloud storage.
    Verifies tenant ownership before allowing deletion.

    Requirements: 14.1, 14.2, 19.1, 19.2, 19.3, 19.4, 19.5, 8.1, 8.2, 8.3, 8.4, 8.5
    """
    require_non_viewer(current_user, "delete files")
    try:
        # Delete file attachment with tenant verification
        import_service = PortfolioImportService(db)
        success = import_service.delete_file_attachment(
            attachment_id=attachment_id,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id
        )

        if not success:
            raise_not_found_error("File attachment", attachment_id)

        return None
    except (FileStorageError, FileUploadError):
        raise
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to delete file attachment")


# ============================================================
# Cross-Portfolio Analysis Endpoints
# ============================================================

def _parse_portfolio_ids(portfolio_ids: Optional[str] = None) -> Optional[List[int]]:
    """Parse comma-separated portfolio IDs from query parameter."""
    if not portfolio_ids:
        return None
    try:
        return [int(pid.strip()) for pid in portfolio_ids.split(",") if pid.strip()]
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="portfolio_ids must be a comma-separated list of integers"
        )


@investment_router.get("/cross-portfolio/consolidated-holdings", response_model=ConsolidatedHoldingsResponse)
async def get_consolidated_holdings(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Get all stocks consolidated across portfolios, showing combined quantities and values"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.get_consolidated_holdings(
            tenant_id=current_user.tenant_id,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get consolidated holdings")


@investment_router.get("/cross-portfolio/overlap-analysis", response_model=OverlapAnalysis)
async def get_overlap_analysis(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Identify which stocks overlap across multiple portfolios"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.get_overlap_analysis(
            tenant_id=current_user.tenant_id,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get overlap analysis")


@investment_router.get("/cross-portfolio/stock-comparison/{symbol}", response_model=StockComparison)
async def get_stock_comparison(
    symbol: str,
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Compare a specific stock's performance across all portfolios that hold it"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.compare_stock(
            tenant_id=current_user.tenant_id,
            symbol=symbol,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to compare stock")


@investment_router.get("/cross-portfolio/exposure-report", response_model=ExposureReport)
async def get_exposure_report(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Get concentration risk report showing each stock's total exposure across all portfolios"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.get_exposure_report(
            tenant_id=current_user.tenant_id,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get exposure report")


@investment_router.get("/cross-portfolio/monthly-comparison", response_model=MonthlyPerformanceComparison)
async def get_monthly_comparison(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    months: int = Query(6, ge=1, le=24, description="Number of months of history"),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Compare month-over-month activity and performance across portfolios"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.get_monthly_comparison(
            tenant_id=current_user.tenant_id,
            months=months,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get monthly comparison")


@investment_router.get("/cross-portfolio/summary", response_model=CrossPortfolioSummary)
async def get_cross_portfolio_summary(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    portfolio_ids: Optional[str] = Query(None, description="Comma-separated portfolio IDs to include")
):
    """Get unified cross-portfolio dashboard summary with key insights"""
    try:
        service = CrossPortfolioService(db)
        ids = _parse_portfolio_ids(portfolio_ids)
        result = service.get_cross_portfolio_summary(
            tenant_id=current_user.tenant_id,
            portfolio_ids=ids
        )
        return result
    except InvestmentError:
        raise
    except Exception as e:
        raise _translate(e, "Failed to get cross-portfolio summary")
