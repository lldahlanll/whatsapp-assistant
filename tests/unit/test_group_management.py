"""Unit tests for GroupManagementUseCase (info grup & pengecekan admin)."""

import pytest

from tests.mocks.mock_gateway import MockMessagingGateway
from whatsapp_platform.application.use_cases.manage_group import GroupManagementUseCase
from whatsapp_platform.domain.exceptions.exceptions import GatewayException
from whatsapp_platform.domain.value_objects.jid import JID

GROUP_JID = JID.parse("120363000@g.us")


@pytest.fixture
def group_uc() -> GroupManagementUseCase:
    return GroupManagementUseCase(MockMessagingGateway())


class TestGroupManagementUseCase:
    @pytest.mark.asyncio
    async def test_get_group_info(self, group_uc):
        info = await group_uc.get_group_info(GROUP_JID)
        assert info["name"] == "Test Group"
        assert info["jid"] == "120363000@g.us"

    @pytest.mark.asyncio
    async def test_get_group_info_raises_for_user_jid(self, group_uc):
        user_jid = JID.parse("6281234567890@s.whatsapp.net")
        with pytest.raises(GatewayException, match="is not a group"):
            await group_uc.get_group_info(user_jid)

    @pytest.mark.asyncio
    async def test_is_admin_true_for_admin(self, group_uc):
        assert await group_uc.is_admin(GROUP_JID, JID.parse("628222@s.whatsapp.net")) is True

    @pytest.mark.asyncio
    async def test_is_admin_false_for_member(self, group_uc):
        # Member tercatat via LID dengan nomor HP 628333, bukan admin
        assert await group_uc.is_admin(GROUP_JID, JID.parse("628333@s.whatsapp.net")) is False

    @pytest.mark.asyncio
    async def test_is_admin_raises_for_user_jid(self, group_uc):
        with pytest.raises(GatewayException, match="is not a group"):
            await group_uc.is_admin(JID.parse("628111@s.whatsapp.net"), JID.parse("628111@s.whatsapp.net"))
