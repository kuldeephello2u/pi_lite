import asyncio
import hashlib
import json
import logging
import os
import struct
from pathlib import Path
from typing import Optional, Any, Dict

logger = logging.getLogger('pi_lite_rpc')


def resolve_repo_root(path: str | None = None) -> Path:
    raw = path or os.environ.get('PI_LITE_TARGET_ROOT') or os.environ.get('PI_LITE_ROOT') or os.getcwd()
    p = Path(raw).expanduser().resolve()
    if p.is_file():
        p = p.parent
    cur = p
    while cur != cur.parent:
        if (cur / '.git').exists() or (cur / '.pi_lite').exists():
            return cur
        cur = cur.parent
    return p


def resolve_data_dir(root: Path) -> Path:
    raw = os.environ.get('PI_LITE_DATA_DIR')
    return Path(raw).expanduser().resolve() if raw else root / '.pi_lite'


def resolve_socket_path(root: Path) -> str:
    raw = os.environ.get('PI_LITE_SOCKET')
    if raw:
        return raw
    digest = hashlib.sha1(str(root).encode('utf-8')).hexdigest()[:12]
    return f'/tmp/pi_lite_xray_{digest}.sock'


class RpcClient:
    def __init__(self, root_path: str | None = None, socket_path: str | None = None):
        self.root_path = resolve_repo_root(root_path)
        self.data_dir = resolve_data_dir(self.root_path)
        self.socket_path = socket_path or resolve_socket_path(self.root_path)
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._connecting = asyncio.Event()  # [FIX] Serialize reconnect attempts
        self._connecting.set()  # Not currently connecting
        self._connected = False
        self._req_counter = 0
        self._futures: Dict[int, asyncio.Future] = {}
        self._reader_task: Optional[asyncio.Task] = None

    async def _read_loop(self):
        try:
            while self._connected:
                raw_len = await self.reader.readexactly(4)
                msg_len = int.from_bytes(raw_len, 'big')
                data = await self.reader.readexactly(msg_len)
                response = json.loads(data)
                resp_id = response.get('id')
                if resp_id is not None and resp_id in self._futures:
                    fut = self._futures.pop(resp_id)
                    if not fut.done():
                        fut.set_result(response)
        except asyncio.IncompleteReadError:
            logger.warning('Substrate EOF. RPC connection lost.')
        except Exception as e:
            logger.error(f'RPC Reader Loop crashed: {e}')
        finally:
            self._connected = False
            for fut in self._futures.values():
                if not fut.done():
                    fut.set_exception(RuntimeError('Connection lost'))
            self._futures.clear()

    async def connect(self):
        async with self._lock:
            if self._connected:
                return
            self._connecting.clear()  # Signal: connecting in progress
            try:
                if not os.path.exists(self.socket_path):
                    raise RuntimeError(
                        f'Pi Lite substrate socket not found: {self.socket_path}. '
                        f'Start pi_server with --root {self.root_path} --data-dir {self.data_dir} --socket {self.socket_path}'
                    )
                logger.info(f'Connecting to substrate at {self.socket_path} for root {self.root_path}...')
                self.reader, self.writer = await asyncio.wait_for(asyncio.open_unix_connection(self.socket_path), timeout=2.0)
                self._connected = True
                self._reader_task = asyncio.create_task(self._read_loop())
                logger.info(f'Connected to substrate at {self.socket_path}')
            finally:
                self._connecting.set()  # Signal: reconnect complete (success or failure)

    async def call(self, method: str, params: dict = None, timeout: float = 10.0) -> Any:
        # [FIX] Wait for any in-progress reconnect to complete
        await self._connecting.wait()
        
        if not self._connected:
            try:
                await self.connect()
            except Exception as e:
                logger.error(f"Failed to connect to substrate: {e}")
                raise RuntimeError(f"Substrate connection failed: {e}")
        
        async with self._lock:
            if not self._connected or not self.writer:
                raise RuntimeError('RPC connection lost')
            
            self._req_counter += 1
            req_id = self._req_counter
            fut = asyncio.get_running_loop().create_future()
            self._futures[req_id] = fut
            
            payload = json.dumps({'id': req_id, 'method': method, 'params': params or {}}).encode('utf-8')
            try:
                self.writer.write(struct.pack('>I', len(payload)) + payload)
                await self.writer.drain()
            except Exception as e:
                self._futures.pop(req_id, None)
                self._connected = False
                logger.error(f"Failed to write to substrate: {e}")
                raise RuntimeError(f"Substrate write failed: {e}")
        
        try:
            response = await asyncio.wait_for(fut, timeout=timeout)
            if response.get('status') == 'error':
                err = response.get('error', {})
                raise RuntimeError(f"Substrate error: {err.get('message')}")
            return response.get('result')
        except asyncio.TimeoutError:
            # [FIX] Only remove if future is still in dict; may have been already removed by _read_loop
            if req_id in self._futures:
                self._futures.pop(req_id, None)
            raise RuntimeError(f'RPC timeout: {method}')
        except asyncio.CancelledError:
            # [FIX] Future was already removed by _read_loop during disconnect
            # or the calling task was cancelled. 
            if req_id in self._futures:
                self._futures.pop(req_id, None)
            raise RuntimeError(f'RPC call cancelled or connection lost: {method}')
        except Exception as e:
            # [FIX] Clean up orphaned future if still present
            if req_id in self._futures:
                self._futures.pop(req_id, None)
            if not self._connected:
                raise RuntimeError(f'RPC connection lost during call: {e}')
            raise

    async def close(self):
        async with self._lock:
            self._connected = False
            if self.writer:
                self.writer.close()
                await self.writer.wait_closed()
            if self._reader_task:
                self._reader_task.cancel()
            self._futures.clear()
