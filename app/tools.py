import asyncio
import json

import httpx

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
)

from app.config import CONFIG, TOOLS_BASE_URL
from app.retrieval import search_knowledge
from app.proposals import propose_ticket

from tools_service.schemas import (
    Account,
    ServiceStatus,
    Ticket,
    ServiceID,
    Priority,
)


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=2000)


class AccountArgs(ToolArgs):
    pass


class ServiceArgs(ToolArgs):
    service_id: ServiceID


class TicketArgs(ToolArgs):
    ticket_id: str = Field(
        pattern=r"^[A-Za-z0-9_-]{1,128}$"
    )


class ProposalArgs(ToolArgs):
    service_id: ServiceID
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=2000)
    priority: Priority

TOOL_REGISTRY = {
    "search_knowledge": (
        "Поиск по документации NimbusDesk.",
        SearchArgs,
    ),
    "get_account": (
        "Получить текущий тариф, квоту и регион "
        "организации пользователя.",
        AccountArgs,
    ),
    "get_service_status": (
        "Проверить актуальное состояние сервиса "
        "в регионе пользователя.",
        ServiceArgs,
    ),
    "get_ticket": (
        "Получить доступное пользователю обращение.",
        TicketArgs,
    ),
    "propose_ticket": (
        "Подготовить и сохранить обращение в техническую поддержку. "
        "ОБЯЗАТЕЛЬНО вызывай при явной просьбе пользователя "
        "создать обращение или изменить ранее подготовленное предложение. "
        "Не заменяй вызов инструмента текстовым описанием обращения. "
        "Возвращает proposal_id и данные подготовленного обращения. "
        "Окончательное создание требует подтверждения пользователя.",
        ProposalArgs,
    ),
}


def get_tool_definitions():
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": schema.model_json_schema(),
            },
        }
        for name, (description, schema)
        in TOOL_REGISTRY.items()
    ]

async def call_tools_api(
    path,
    token,
    result_schema,
    config,
):
    timeout = config["limits"]["tool_timeout_seconds"]

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{TOOLS_BASE_URL.rstrip('/')}{path}",
            headers={
                "Authorization": f"Bearer {token}",
            },
        )

        response.raise_for_status()

        result = result_schema.model_validate(
            response.json()
        )

        return result.model_dump(mode="json")

async def execute_tool(
    name,
    arguments,
    identity,
    session_id,
    token,
    config=None,
):
    config = config or CONFIG

    if name not in TOOL_REGISTRY:
        return {
            "ok": False,
            "error": "unknown_tool",
        }

    schema = TOOL_REGISTRY[name][1]

    # Validate arguments
    try:
        if isinstance(arguments, str):
            arguments = json.loads(arguments)

        args = schema.model_validate(arguments)

    except (ValidationError, ValueError, TypeError):
        return {
            "ok": False,
            "error": "invalid_arguments",
        }

    try:
        if name == "search_knowledge":
            rows = await asyncio.to_thread(
                search_knowledge,
                args.query,
                identity,
                config,
            )

            result = [
                {
                    "document_id": row["document_id"],
                    "version": row["version"],
                    "chunk_id": row["chunk_id"],
                    "content": row["content"],
                    "score": float(row["score"]),
                    "source_kind": row["source_kind"],
                }
                for row in rows
            ]

        elif name == "get_account":
            result = await call_tools_api(
                "/account",
                token,
                Account,
                config,
            )

        elif name == "get_service_status":
            result = await call_tools_api(
                f"/services/{args.service_id}",
                token,
                ServiceStatus,
                config,
            )

        elif name == "get_ticket":
            result = await call_tools_api(
                f"/tickets/{args.ticket_id}",
                token,
                Ticket,
                config,
            )

        elif name == "propose_ticket":
            result = await asyncio.to_thread(
                propose_ticket,
                identity,
                session_id,
                **args.model_dump(),
            )

        return {
            "ok": True,
            "data": result,
        }

    except httpx.HTTPStatusError as exc:
        return {
            "ok": False,
            "error": "http_error",
            "status_code": exc.response.status_code,
        }

    except httpx.TimeoutException:
        return {
            "ok": False,
            "error": "tool_timeout",
        }

    except httpx.RequestError:
        return {
            "ok": False,
            "error": "service_unavailable",
        }

    except Exception:
        return {
            "ok": False,
            "error": "tool_execution_failed",
        }