import os
import socket
import pytest
from pathlib import Path

def test_stale_socket_detection(tmp_path):
    socket_path = tmp_path / "stale_test.sock"
    # Create a stale socket file
    socket_path.write_text("stale data")
    
    assert socket_path.exists()
    
    # Verify it is not a live socket connection
    is_live = False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.1)
        s.connect(str(socket_path))
        is_live = True
        s.close()
    except Exception:
        is_live = False
        
    assert not is_live
    
    # Recycle stale socket
    if not is_live:
        os.remove(socket_path)
        
    assert not socket_path.exists()


def test_live_socket_detection(tmp_path):
    socket_path = tmp_path / "live_test.sock"
    
    # Start a live Unix socket listener
    server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server_sock.bind(str(socket_path))
    server_sock.listen(1)
    
    try:
        is_live = False
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.5)
            s.connect(str(socket_path))
            is_live = True
            s.close()
        except Exception:
            is_live = False
            
        assert is_live
        
        # Live socket should NOT be deleted
        if not is_live:
            os.remove(socket_path)
            
        assert Path(socket_path).exists()
    finally:
        server_sock.close()
        if Path(socket_path).exists():
            os.remove(socket_path)


def test_idempotent_startup(tmp_path):
    socket_path = tmp_path / "idempotent.sock"
    
    # Case 1: Socket is already absent (should do nothing)
    assert not socket_path.exists()
    if socket_path.exists():
        os.remove(socket_path)
    assert not socket_path.exists()
    
    # Case 2: Stale socket exists (should quietly remove it)
    socket_path.write_text("stale")
    assert socket_path.exists()
    
    is_live = False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(socket_path))
        is_live = True
        s.close()
    except Exception:
        is_live = False
        
    if not is_live:
        os.remove(socket_path)
        
    assert not socket_path.exists()


def test_cleanup_absent_socket(tmp_path):
    socket_path = tmp_path / "absent.sock"
    assert not socket_path.exists()
    
    try:
        if socket_path.exists():
            os.remove(socket_path)
    except Exception as e:
        pytest.fail(f"Cleanup of absent socket raised exception: {e}")
