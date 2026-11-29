"""
Публичный прокси для Render.

Render надёжно определяет только "настоящие" HTTP-серверы (aiohttp и т.п.) как
открытый порт — голый ответ библиотеки `websockets` он почему-то не засчитывает,
и из-за этого реальный WS-сервер (core/websocket_server.py) не считался "живым".

Этот процесс слушает публичный $PORT через aiohttp (Render его видит без проблем),
отвечает 200 OK на обычные HTTP-запросы, а WebSocket-апгрейды на /xiaozhi/v1/
прозрачно проксирует на настоящий сервер, который в этой конфигурации слушает
только localhost (см. render_config_gen.py: server.ip=127.0.0.1).
"""
import os
import asyncio
import aiohttp
from aiohttp import web

INTERNAL_WS_URL = "ws://127.0.0.1:{port}/xiaozhi/v1/"


async def health(request: web.Request) -> web.Response:
    return web.Response(text="OK\n")


async def ws_proxy(request: web.Request) -> web.WebSocketResponse:
    internal_port = int(os.environ.get("INTERNAL_WS_PORT", "9001"))
    target = INTERNAL_WS_URL.format(port=internal_port)
    if request.query_string:
        target = f"{target}?{request.query_string}"

    ws_client = web.WebSocketResponse(max_msg_size=0)
    await ws_client.prepare(request)

    # Пробрасываем те же заголовки, что прислало устройство (Device-Id, Client-Id, Authorization).
    forward_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() in ("device-id", "client-id", "authorization", "protocol-version")
    }

    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            target, headers=forward_headers, max_msg_size=0
        ) as ws_upstream:

            async def client_to_upstream():
                async for msg in ws_client:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        await ws_upstream.send_str(msg.data)
                    elif msg.type == aiohttp.WSMsgType.BINARY:
                        await ws_upstream.send_bytes(msg.data)
                    elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                        break
                await ws_upstream.close()

            async def upstream_to_client():
                async for msg in ws_upstream:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        await ws_client.send_str(msg.data)
                    elif msg.type == aiohttp.WSMsgType.BINARY:
                        await ws_client.send_bytes(msg.data)
                    elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                        break
                await ws_client.close()

            await asyncio.gather(client_to_upstream(), upstream_to_client(), return_exceptions=True)

    return ws_client


app = web.Application()
app.add_routes(
    [
        web.get("/", health),
        web.get("/xiaozhi/ota/", health),
        web.get("/xiaozhi/v1/", ws_proxy),
    ]
)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    web.run_app(app, host="0.0.0.0", port=port)
