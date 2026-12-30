"""User name and password login, against a broker that verifies the password."""

from __future__ import annotations

import asyncio

import aiomqtt
import pytest
from passlib.hash import sha512_crypt

from zelos_extension_mqtt import actions
from zelos_extension_mqtt.cli import app
from zelos_extension_mqtt.client import MqttRunner

from .conftest import free_port, run_broker, wait_until


@pytest.fixture(scope="module")
def login_broker(tmp_path_factory) -> int:
    """A broker that accepts only zelos / hunter2; yields its port."""
    users = tmp_path_factory.mktemp("login") / "passwd"
    # Few rounds: Windows hashes in pure Python, and the default outlasts the connect timeout.
    users.write_text(f"zelos:{sha512_crypt.using(rounds=1000).hash('hunter2')}\n")
    port = free_port()
    config = {
        "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
        "plugins": {
            "amqtt.plugins.authentication.FileAuthPlugin": {"password_file": str(users)},
        },
    }
    with run_broker(config):
        yield port


async def test_a_configured_login_traces(login_broker):
    login = {"username": "zelos", "password": "hunter2"}
    config = {"brokers": [{"name": "plant", "host": "127.0.0.1", "port": login_broker, **login}]}
    advanced = app.resolve_advanced(config)
    [client] = app.build_clients(app.resolve_brokers(config, advanced), advanced)
    client.start(None)
    runner = MqttRunner([client])
    task = asyncio.create_task(runner._run_async())
    try:
        await wait_until(lambda: client.connected)
        async with aiomqtt.Client("127.0.0.1", login_broker, **login) as publisher:
            await publisher.publish("login/temp", "21.5", qos=1)
        await wait_until(lambda: client.messages == 1)
        assert "hunter2" not in str(client.status())
    finally:
        runner.stop()
        await asyncio.wait_for(task, 10)


def test_auto_config_logs_in_and_returns_no_password(login_broker):
    broker = {"host": "127.0.0.1", "port": login_broker}
    form = [
        {**broker, "name": "right", "username": "zelos", "password": "hunter2"},
        {**broker, "name": "wrong", "username": "zelos", "password": "hunter3"},
        {**broker, "name": "none"},
    ]
    result = actions.auto_config({"brokers": form})
    # amqtt drops a bad login without a CONNACK; Mosquitto's refusal is in test_interop.
    assert result["message"].startswith(
        f"Connected to right at 127.0.0.1:{login_broker} (plain). Couldn't connect to wrong at "
    )
    assert "Couldn't connect to none at " in result["message"]
    assert result["config"] == {}
