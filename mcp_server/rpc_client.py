import asyncio
import json
import logging
import os
import struct
from typing import Optional, Any, Dict

logger = logging.getLogger('pi_lite_rpc')

OFFLINE_GUIDANCE = (
    "Pi Lite substrate is offline or unreachable. "
    "Start it with: bash pi_lite_start.sh --root <target-repo>"
)


class RpcClient:
    def __init__(self, socket_path: str = "/tmp/pi_lite_xray.sock"):
        self.socket_path = socket_path
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._connected = False
        self._req_counter = 0
        self._futures: Dict[int, asyncio.Future] = {}
        self._reader_task: Optional[asyncio.Task] = None

    def _offline_error(self, cause: Exception | None = None) -> RuntimeError:
        details = f" Socket: {self.socket_path}."
        if cause:
            details += f" Cause: {cause}"
        return RuntimeError(f"{OFFLINE_GUIDANCE}{details}")

    async def _read_loop(self):
        try:
            while self._connected:
                raw_len = await self.reader.readexactly(4)
                msg_len = int.from_bytes(raw_len, "big")
                data = await self.reader.readexactly(msg_len)

                response = json.loads(data)
                resp_id = response.get("id")

                if resp_id is not None and resp_id in self._futures:
                    fut = self._futures.pop(resp_id)
                    if not fut.done():
                        fut.set_result(response)
        except asyncio.IncompleteReadError:
            logger.warning("Substrate EOF. RPC connection lost.")
        except Exception as e:
            logger.error(f"RPC Reader Loop crashed: {e}")
        finally:
            self._connected = False
            for fut in self._futures.values():
                if not fut.done():
                    fut.set_exception(self._offline_error())
            self._futures.clear()

    async def connect(self):
        async with self._lock:
            if self._connected:
                return

            last_error: Exception | None = None
            for attempt in range(1, 11):
                logger.info(f"Connecting to substrate at {self.socket_path} (attempt {attempt}/10)...")
                try:
                    self.reader, self.writer = await asyncio.wait_for(
                        asyncio.open_unix_connection(self.socket_path),
                        timeout=2.0,
                    )
                    self._connected = True
                    self._reader_task = asyncio.create_task(self._read_loop())
                    logger.info(f"Connected to substrate at {self.socket_path}")
                    return
                except Exception as e:
                    last_error = e
                    self.reader = None
                    self.writer = None
                    self._connected = False
                    await asyncio.sleep(0.5)

            logger.error(f"Failed to connect to RPC after retries: {last_error}")
            raise self._offline_error(last_error)

    async def _call_inner(self, method: str, params: dict = None, timeout: float = 10.0) -> Any:
        async with self._lock:
            if not self._connected or not self.writer:
                raise self._offline_error()

            self._req_counter += 1
            req_id = self._req_counter

            fut = asyncio.get_running_loop().create_future()
            self._futures[req_id] = fut

            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }).encode("utf-8")

            try:
                self.writer.write(struct.pack(">I", len(payload)) + payload)
                await self.writer.drain()
            except Exception as e:
                self._futures.pop(req_id, None)
                self._connected = False
                raise self._offline_error(e)

        try:
            response = await asyncio.wait_for(fut, timeout=timeout)
            if response.get("status") == "error":
                err = response.get("error", {})
                raise RuntimeError(f"Substrate error: {err.get('message')}")
            return response.get("result")
        except asyncio.TimeoutError as e:
            self._futures.pop(req_id, None)
            raise e
        except Exception:
            self._futures.pop(req_id, None)
            raise

    async def call(self, method: str, params: dict = None, timeout: float = 10.0) -> Any:
        max_attempts = 3
        backoff = 0.2
        last_error = None

        for attempt in range(1, max_attempts + 1):
            try:
                if not self._connected:
                    await self.connect()

                return await self._call_inner(method, params, timeout=timeout)

            except Exception as e:
                last_error = e
                # Do not retry on substrate logical errors
                if isinstance(e, RuntimeError) and "Substrate error" in str(e):
                    raise e

                # Reset connection state on socket failure, EOF, or timeout
                self._connected = False
                if self.writer:
                    try:
                        self.writer.close()
                    except Exception:
                        pass
                    self.writer = None
                self.reader = None

                if attempt == max_attempts:
                    break

                sleep_time = backoff * (2 ** (attempt - 1))
                logger.warning(
                    f"Pi Lite call '{method}' failed (attempt {attempt}/{max_attempts}): {e}. "
                    f"Retrying in {sleep_time:.2f}s..."
                )
                await asyncio.sleep(sleep_time)

        # Classify the error using a lightweight heartbeat ping if the failed method wasn't heartbeat itself
        connected_successfully = False
        if method != "heartbeat":
            try:
                # Fast heartbeat check
                await asyncio.wait_for(self.connect(), timeout=2.0)
                connected_successfully = True
                await self._call_inner("heartbeat", {}, timeout=1.0)
            except Exception:
                pass

        if not connected_successfully:
            raise RuntimeError(
                f"Pi Lite substrate is offline or unreachable. "
                f"Last error: {last_error}. {OFFLINE_GUIDANCE}"
            )
        else:
            raise RuntimeError(
                f"Pi Lite substrate is busy or locked. "
                f"Last error: {last_error}. The substrate is running but did not respond within {timeout}s."
            )


    async def close(self):
        async with self._lock:
            self._connected = False
            if self.writer:
                self.writer.close()
                await self.writer.wait_closed()
            if self._reader_task:
                self._reader_task.cancel()
            self._futures.clear()
