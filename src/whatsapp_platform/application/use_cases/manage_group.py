"""GroupManagementUseCase: info grup dan pengecekan admin (dipakai pengingat di grup)."""

import structlog

from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.domain.exceptions.exceptions import GatewayException
from whatsapp_platform.domain.value_objects.jid import JID

logger = structlog.get_logger()


class GroupManagementUseCase:
    def __init__(self, gateway: IMessagingGateway) -> None:
        self.gateway = gateway

    async def get_group_info(self, group_jid: JID) -> dict:
        if not group_jid.is_group:
            raise GatewayException("Target JID is not a group")
        return await self.gateway.get_group_info(group_jid)

    async def is_admin(self, group_jid: JID, member_jid: JID) -> bool:
        """True jika ``member_jid`` admin grup. Gagal ambil info grup -> exception (pemanggil fail closed)."""
        info = await self.get_group_info(group_jid)
        for participant in info.get("participants", []):
            if not participant.get("is_admin"):
                continue
            # Participant bisa tercatat sebagai nomor HP maupun LID; cocokkan keduanya.
            ids = {participant.get("phone") or "", (participant.get("jid") or "").split("@")[0]}
            if member_jid.user in ids:
                return True
        return False
