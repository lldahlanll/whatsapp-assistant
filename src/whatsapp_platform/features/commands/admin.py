"""Pemeriksaan admin bot (`AI_ADMIN_JIDS`) untuk semua perintah."""

from collections.abc import Collection

from whatsapp_platform.domain.entities.message import Message


def is_bot_admin(msg: Message, admin_jids: Collection[str]) -> bool:
    """Admin = pengirim yang terdaftar di AI_ADMIN_JIDS (nomor atau JID lengkap).

    Pesan dari nomor bot sendiri tidak pernah sampai ke sini (router mengabaikan is_from_me).
    """
    return str(msg.sender_jid) in admin_jids or msg.sender_jid.user in admin_jids
