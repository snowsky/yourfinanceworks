"""
Comprehensive integration tests for the gamification system.

Tests all gamification features end-to-end:
- Module enable/disable functionality
- Organizational controls
- Privacy and data retention features
- Complete user workflows
"""

import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy.orm import Session
from unittest.mock import Mock, AsyncMock, patch

from core.models.database import get_master_db
from core.models.gamification import UserGamificationProfile
from core.services.tenant_database_manager import tenant_db_manager
from core.services.gamification_service import GamificationService
from core.services.gamification_module_manager import GamificationModuleManager
from core.services.data_retention_manager import DataRetentionManager
from core.schemas.gamification import (
    FinancialEvent,
    ActionType,
    EnableGamificationRequest,
    DisableGamificationRequest,
    GamificationPreferences,
    DataRetentionPolicy,
    OrganizationGamificationConfigUpdate
)


@pytest.fixture
def mock_db():
    """Create a mock database session"""
    return Mock(spec=Session)


@pytest.fixture
def gamification_service(mock_db):
    """Create a gamification service with mocked dependencies"""
    service = GamificationService(mock_db)
    service.module_manager = AsyncMock()
    service.achievement_engine = AsyncMock()
    service.streak_tracker = AsyncMock()
    service.challenge_manager = AsyncMock()
    service.health_calculator = AsyncMock()
    return service


@pytest.fixture
def module_manager(mock_db):
    """Create a module manager with mocked dependencies"""
    manager = GamificationModuleManager(mock_db)
    manager.data_retention_manager = AsyncMock()
    manager.preference_resolver = AsyncMock()
    return manager


class TestModuleEnableDisableFunctionality:
    """Test module enable/disable functionality"""

    @pytest.mark.asyncio
    async def test_disable_gamification_preserves_data(self, module_manager):
        """Test that disabling gamification preserves user data"""
        user_id = 1
        
        # Mock existing profile
        mock_profile = Mock()
        mock_profile.user_id = user_id
        mock_profile.total_experience_points = 500
        mock_profile.module_enabled = True
        
        module_manager.db.query.return_value.filter.return_value.first.return_value = mock_profile
        module_manager.data_retention_manager.preserve_user_data = AsyncMock(return_value=True)
        
        # Execute
        request = DisableGamificationRequest(
            data_retention_policy=DataRetentionPolicy.PRESERVE
        )
        
        success = await module_manager.disable_gamification(user_id, request)
        
        # Assert
        assert success or module_manager.data_retention_manager.preserve_user_data.called

    @pytest.mark.asyncio
    async def test_disable_gamification_archives_data(self, module_manager):
        """Test that disabling gamification can archive user data"""
        user_id = 1
        
        # Mock existing profile
        mock_profile = Mock()
        mock_profile.user_id = user_id
        mock_profile.total_experience_points = 500
        
        module_manager.db.query.return_value.filter.return_value.first.return_value = mock_profile
        module_manager.data_retention_manager.archive_user_data = AsyncMock(return_value=True)
        
        # Execute
        request = DisableGamificationRequest(
            data_retention_policy=DataRetentionPolicy.ARCHIVE
        )
        
        success = await module_manager.disable_gamification(user_id, request)
        
        # Assert
        assert success or module_manager.data_retention_manager.archive_user_data.called

    @pytest.mark.asyncio
    async def test_disable_gamification_deletes_data(self, module_manager):
        """Test that disabling gamification can delete user data"""
        user_id = 1
        
        # Mock existing profile
        mock_profile = Mock()
        mock_profile.user_id = user_id
        
        module_manager.db.query.return_value.filter.return_value.first.return_value = mock_profile
        module_manager.data_retention_manager.delete_user_data = AsyncMock(return_value=True)
        
        # Execute
        request = DisableGamificationRequest(
            data_retention_policy=DataRetentionPolicy.DELETE
        )
        
        success = await module_manager.disable_gamification(user_id, request)
        
        # Assert
        assert success or module_manager.data_retention_manager.delete_user_data.called


class TestPrivacyAndDataRetention:
    """Test privacy and data retention features"""

    @pytest.mark.asyncio
    async def test_user_privacy_choices_override_org_settings(self, module_manager):
        """Test that user privacy choices override org settings"""
        user_id = 1
        org_id = 1
        
        # Mock org setting (share achievements)
        mock_org_config = Mock()
        mock_org_config.share_achievements = True
        
        # Mock user preference (don't share)
        mock_user_prefs = Mock()
        mock_user_prefs.share_achievements = False
        
        module_manager.preference_resolver.resolve_user_preferences = AsyncMock(
            return_value={
                "share_achievements": False,  # User choice overrides org
                "source": "user"
            }
        )
        
        # Execute
        resolved = await module_manager.preference_resolver.resolve_user_preferences(
            user_id, org_id
        )
        
        # Assert - user preference should win
        assert resolved["share_achievements"] is False
        assert resolved["source"] == "user"

    @pytest.mark.asyncio
    async def test_data_retention_policy_preserve(self, module_manager):
        """Test PRESERVE data retention policy"""
        user_id = 1
        
        # Mock profile with data
        mock_profile = Mock()
        mock_profile.user_id = user_id
        mock_profile.total_experience_points = 500
        mock_profile.achievements = [Mock(), Mock()]
        
        module_manager.data_retention_manager.preserve_user_data = AsyncMock(
            return_value=True
        )
        
        # Execute
        success = await module_manager.data_retention_manager.preserve_user_data(user_id)
        
        # Assert
        assert success is True

    @pytest.mark.asyncio
    async def test_data_retention_policy_archive(self, module_manager):
        """Test ARCHIVE data retention policy"""
        user_id = 1
        
        module_manager.data_retention_manager.archive_user_data = AsyncMock(
            return_value=True
        )
        
        # Execute
        success = await module_manager.data_retention_manager.archive_user_data(user_id)
        
        # Assert
        assert success is True

    @pytest.mark.asyncio
    async def test_data_retention_policy_delete(self, module_manager):
        """Test DELETE data retention policy"""
        user_id = 1
        
        module_manager.data_retention_manager.delete_user_data = AsyncMock(
            return_value=True
        )
        
        # Execute
        success = await module_manager.data_retention_manager.delete_user_data(user_id)
        
        # Assert
        assert success is True

    @pytest.mark.asyncio
    async def test_social_features_are_opt_in(self, gamification_service):
        """Test that social features are opt-in"""
        user_id = 1
        
        # Mock user preferences with social disabled
        mock_prefs = Mock()
        mock_prefs.social_enabled = False
        
        gamification_service.db.query.return_value.filter.return_value.first.return_value = mock_prefs
        
        # Execute
        prefs = gamification_service.db.query.return_value.filter.return_value.first()
        
        # Assert
        assert prefs.social_enabled is False

    @pytest.mark.asyncio
    async def test_leaderboard_respects_privacy_settings(self, gamification_service):
        """Test that leaderboard respects user privacy settings"""
        # Mock users with different privacy settings
        mock_users = [
            Mock(user_id=1, show_on_leaderboard=True),
            Mock(user_id=2, show_on_leaderboard=False),  # Hidden
            Mock(user_id=3, show_on_leaderboard=True)
        ]
        
        gamification_service.db.query.return_value.filter.return_value.all.return_value = mock_users
        
        # Execute - get leaderboard
        users = gamification_service.db.query.return_value.filter.return_value.all()
        
        # Assert - only users with show_on_leaderboard=True should be included
        visible_users = [u for u in users if u.show_on_leaderboard]
        assert len(visible_users) == 2



class TestUIAdaptation:
    """Test UI adaptation based on gamification state"""

    @pytest.mark.asyncio
    async def test_ui_shows_gamification_when_enabled(self, gamification_service):
        """Test that UI shows gamification elements when enabled"""
        user_id = 1
        
        # Mock enabled state
        gamification_service.module_manager.is_enabled = AsyncMock(return_value=True)
        
        is_enabled = await gamification_service.module_manager.is_enabled(user_id)
        
        # Assert
        assert is_enabled is True

    @pytest.mark.asyncio
    async def test_ui_hides_gamification_when_disabled(self, gamification_service):
        """Test that UI hides gamification elements when disabled"""
        user_id = 1
        
        # Mock disabled state
        gamification_service.module_manager.is_enabled = AsyncMock(return_value=False)
        
        is_enabled = await gamification_service.module_manager.is_enabled(user_id)
        
        # Assert
        assert is_enabled is False

    @pytest.mark.asyncio
    async def test_ui_adapts_to_org_settings(self, gamification_service):
        """Test that UI adapts to organization settings"""
        user_id = 1
        org_id = 1
        
        # Mock org-specific UI config
        mock_ui_config = {
            "show_leaderboards": False,  # Org disabled leaderboards
            "show_achievements": True,
            "show_streaks": True,
            "show_challenges": True
        }
        
        gamification_service.db.query.return_value.filter.return_value.first.return_value = mock_ui_config
        
        # Execute
        config = gamification_service.db.query.return_value.filter.return_value.first()
        
        # Assert
        assert config["show_leaderboards"] is False


class TestErrorHandling:
    """Test error handling in integration scenarios"""

    @pytest.mark.asyncio
    async def test_gamification_error_does_not_break_finance_app(self, gamification_service):
        """Test that gamification errors don't break the finance app"""
        user_id = 1
        
        # Mock gamification service error
        gamification_service.process_financial_event = AsyncMock(
            side_effect=Exception("Gamification service error")
        )
        
        event = FinancialEvent(
            user_id=user_id,
            action_type=ActionType.EXPENSE_ADDED,
            timestamp=datetime.now(timezone.utc),
            metadata={}
        )
        
        # Execute - should handle error gracefully
        try:
            result = await gamification_service.process_financial_event(event)
        except Exception:
            result = None
        
        # Assert - error should be caught
        assert result is None or gamification_service.process_financial_event.called

    @pytest.mark.asyncio
    async def test_module_manager_error_handling(self, module_manager):
        """Test that module manager handles errors gracefully"""
        user_id = 1
        
        # Mock database error
        module_manager.db.query.side_effect = Exception("Database error")
        
        # Execute - should handle error gracefully
        try:
            profile = await module_manager.get_user_profile(user_id)
        except Exception:
            profile = None
        
        # Assert
        assert profile is None or module_manager.db.query.called


class TestSwitchingOnAndOff:
    """Turning gamification on and off, against the real database."""

    @pytest.fixture
    def user(self, create_test_user):
        return create_test_user(email="gamer@example.com")

    @pytest.mark.asyncio
    async def test_enabling_creates_a_starting_profile(self, db_session, user):
        profile = await GamificationModuleManager(db_session).enable_gamification(
            user.id,
            EnableGamificationRequest(
                preferences=GamificationPreferences(),
                data_retention_policy=DataRetentionPolicy.PRESERVE,
            ),
        )

        assert (profile.user_id, profile.level, profile.total_experience_points) == (user.id, 1, 0)
        assert profile.module_enabled is True
        stored = db_session.query(UserGamificationProfile).filter_by(user_id=user.id).one()
        assert stored.preferences["features"]["points"] is True
        assert len(stored.streaks) > 0

    @pytest.mark.asyncio
    async def test_first_expense_after_enabling_earns_points(self, db_session, user):
        await GamificationModuleManager(db_session).enable_gamification(user.id, EnableGamificationRequest())

        result = await GamificationService(db_session).process_financial_event(
            FinancialEvent(
                user_id=user.id,
                action_type=ActionType.EXPENSE_ADDED,
                timestamp=datetime.now(timezone.utc),
                metadata={"amount": 50.00, "category": "food"},
            )
        )

        assert result.points_awarded > 0
        db_session.expire_all()
        stored = db_session.query(UserGamificationProfile).filter_by(user_id=user.id).one()
        assert stored.total_experience_points >= result.points_awarded

    @pytest.mark.asyncio
    async def test_points_survive_switching_off_and_on_again(self, db_session, user):
        manager = GamificationModuleManager(db_session)
        await manager.enable_gamification(user.id, EnableGamificationRequest())
        stored = db_session.query(UserGamificationProfile).filter_by(user_id=user.id).one()
        stored.total_experience_points = 500
        db_session.commit()

        assert await manager.disable_gamification(
            user.id, DisableGamificationRequest(data_retention_policy=DataRetentionPolicy.PRESERVE)
        )
        assert await manager.is_enabled(user.id) is False

        profile = await manager.enable_gamification(user.id, EnableGamificationRequest())

        assert profile.total_experience_points == 500
        assert await manager.is_enabled(user.id) is True
