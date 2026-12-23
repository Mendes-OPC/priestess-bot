"""Configuração das Guilds na tabela única: GUILD#<id> / CONFIG (seção 7.2)."""

from datetime import datetime
from typing import Any

from priestess.adapters.dynamodb.codec import des, infra, iso, query_all, ser
from priestess.adapters.dynamodb.table import GSI1
from priestess.domain.guild import GuildConfig

ACTIVE_INDEX = "GUILDS"


def _key(guild_id: str) -> dict[str, Any]:
    return ser({"PK": f"GUILD#{guild_id}", "SK": "CONFIG"})


def _from_item(item: dict[str, Any]) -> GuildConfig:
    return GuildConfig(
        guild_id=item["guild_id"],
        channels=item.get("channels", {}),
        setup_complete=item.get("setup_complete", False),
        active=item.get("active", False),
        setup_error=item.get("setup_error"),
    )


class DynamoGuildRepository:
    def __init__(self, client: Any, table_name: str) -> None:
        self._db = client
        self._table = table_name

    def get(self, guild_id: str) -> GuildConfig | None:
        with infra("guild.get"):
            resp = self._db.get_item(TableName=self._table, Key=_key(guild_id), ConsistentRead=True)
        return _from_item(des(resp["Item"])) if "Item" in resp else None

    def ensure(self, guild_id: str, now: datetime) -> GuildConfig:
        """Um único update idempotente: cria, ou reativa uma Guild que reinstalou o bot."""
        with infra("guild.ensure"):
            resp = self._db.update_item(
                TableName=self._table,
                Key=_key(guild_id),
                UpdateExpression=(
                    "SET guild_id = :g, active = :t, GSI1PK = :idx, GSI1SK = :gsk, "
                    "channels = if_not_exists(channels, :empty), "
                    "setup_complete = if_not_exists(setup_complete, :f), "
                    "created_at = if_not_exists(created_at, :now) "
                    "REMOVE deactivated_reason"
                ),
                ExpressionAttributeValues=ser(
                    {
                        ":g": guild_id,
                        ":t": True,
                        ":f": False,
                        ":idx": ACTIVE_INDEX,
                        ":gsk": f"GUILD#{guild_id}",
                        ":empty": {},
                        ":now": iso(now),
                    }
                ),
                ReturnValues="ALL_NEW",
            )
        return _from_item(des(resp["Attributes"]))

    def save_channel(self, guild_id: str, key: str, channel_id: str) -> None:
        with infra("guild.save_channel"):
            self._db.update_item(
                TableName=self._table,
                Key=_key(guild_id),
                UpdateExpression="SET channels.#k = :id",
                ExpressionAttributeNames={"#k": key},
                ExpressionAttributeValues=ser({":id": channel_id}),
            )

    def finish_setup(self, guild_id: str, complete: bool, error: str | None) -> None:
        values: dict[str, Any] = {":c": complete}
        update = "SET setup_complete = :c"
        if error:
            update += ", setup_error = :e"
            values[":e"] = error
        else:
            update += " REMOVE setup_error"
        with infra("guild.finish_setup"):
            self._db.update_item(
                TableName=self._table,
                Key=_key(guild_id),
                UpdateExpression=update,
                ExpressionAttributeValues=ser(values),
            )

    def list_active(self) -> list[str]:
        items = query_all(
            self._db,
            self._table,
            "guild.list_active",
            IndexName=GSI1,
            KeyConditionExpression="GSI1PK = :idx",
            ExpressionAttributeValues=ser({":idx": ACTIVE_INDEX}),
        )
        return [i["guild_id"] for i in items]

    def deactivate(self, guild_id: str, reason: str) -> None:
        with infra("guild.deactivate"):
            self._db.update_item(
                TableName=self._table,
                Key=_key(guild_id),
                UpdateExpression="SET active = :f, deactivated_reason = :r REMOVE GSI1PK, GSI1SK",
                ExpressionAttributeValues=ser({":f": False, ":r": reason}),
            )
