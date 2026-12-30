"""Runtime atomic hot-reload of managed_local_ports and managed_remote_peers."""

import pytest

from helpers import (
    NS6_ADDR_A,
    NS6_ADDR_B,
    NS_A,
    NS_ADDR_A,
    NS_ADDR_B,
    NS_B,
    PORTS_A,
    PORTS_B,
    assert_completed,
    cleanup_netns_topology,
    ensure_netns_topology,
    make_netns_output_flag_probe,
    make_netns_output_probe,
    parse_guest_json,
    probe_comment,
    read_module_stat,
    read_module_stats,
    require_nft_or_skip,
    run_guest_python,
    run_guest_scenario,
    run_netns_scenario,
    run_ping_pong,
    spawn_netns_scenario,
    wait_for_flows_current,
)

PARAM_ROOT = "/sys/module/phantun/parameters"


def _read_param(vm, name):
    res = run_guest_python(
        vm,
        f"""
from pathlib import Path
print(Path('{PARAM_ROOT}/{name}').read_text(), end='')
""",
    )
    return res.stdout


def _write_param(vm, name, value):
    res = run_guest_python(
        vm,
        f"""
import errno
import json
from pathlib import Path

try:
    Path('{PARAM_ROOT}/{name}').write_text({value!r})
except OSError as exc:
    print(json.dumps({{"ok": False, "errno": exc.errno, "strerror": exc.strerror}}))
else:
    print(json.dumps({{"ok": True, "errno": 0}}))
""",
    )
    return parse_guest_json(res.stdout, f"write_param({name})")


def _assert_write_ok(vm, name, value):
    result = _write_param(vm, name, value)
    if not result["ok"]:
        pytest.fail(f"expected write to {name}={value!r} to succeed, got {result!r}")


def _assert_write_einval(vm, name, value):
    result = _write_param(vm, name, value)
    if result["ok"] or result["errno"] != 22:
        pytest.fail(f"expected EINVAL (22) for {name}={value!r}, got {result!r}")


def test_hot_reload_add_remove_and_clear_dimensions_ipv4(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    alt_src_port = PORTS_A[1]
    alt_dst_port = PORTS_B[1]

    phantun_module.load(
        managed_netns="all",
        managed_local_ports=f"{src_port},{dst_port}",
    )
    ensure_netns_topology(vm)
    require_nft_or_skip(vm)

    try:
        assert _read_param(vm, "managed_local_ports") == f"{src_port},{dst_port}\n"
        assert _read_param(vm, "managed_remote_peers") == "\n"
        assert read_module_stat(vm, "config_generation") == 0

        # Add remote peers alongside local ports (intersection mode).
        peers_val = f"{NS_ADDR_A}:{src_port},{NS_ADDR_B}:{dst_port}"
        _assert_write_ok(vm, "managed_remote_peers", peers_val + "\n")
        assert _read_param(vm, "managed_remote_peers") == peers_val + "\n"
        assert read_module_stat(vm, "config_generation") == 1
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)

        # Clear managed_local_ports while remote peers remain non-empty (peer-only mode).
        _assert_write_ok(vm, "managed_local_ports", "\n")
        assert _read_param(vm, "managed_local_ports") == "\n"
        assert _read_param(vm, "managed_remote_peers") == peers_val + "\n"
        assert read_module_stat(vm, "config_generation") == 2
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)

        # Switch to a new local port set and clear managed_remote_peers (local-only mode).
        _assert_write_ok(vm, "managed_local_ports", f"{alt_src_port},{alt_dst_port}")
        assert _read_param(vm, "managed_local_ports") == f"{alt_src_port},{alt_dst_port}\n"
        assert read_module_stat(vm, "config_generation") == 3

        _assert_write_ok(vm, "managed_remote_peers", "   \n")
        assert _read_param(vm, "managed_remote_peers") == "\n"
        assert read_module_stat(vm, "config_generation") == 4

        probe_a = make_netns_output_probe(vm, NS_A, [(NS_ADDR_A, alt_src_port, NS_ADDR_B, alt_dst_port)])
        try:
            run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, alt_src_port, alt_dst_port)
            assert probe_a.packets(vm, probe_comment("udp", NS_ADDR_A, alt_src_port, NS_ADDR_B, alt_dst_port)) == 0
            assert probe_a.packets(vm, probe_comment("tcp", NS_ADDR_A, alt_src_port, NS_ADDR_B, alt_dst_port)) > 0
        finally:
            probe_a.cleanup(vm)
    finally:
        cleanup_netns_topology(vm)


@pytest.mark.usefixtures("ipv6_runtime")
def test_hot_reload_ipv6_remote_peers(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    peer_v6_a = f"[{NS6_ADDR_A}]:{src_port}"
    peer_v6_b = f"[{NS6_ADDR_B}]:{dst_port}"

    phantun_module.load(
        managed_netns="all",
        managed_local_ports=f"{src_port},{dst_port}",
    )
    ensure_netns_topology(vm, with_ipv6=True)
    require_nft_or_skip(vm)

    try:
        _assert_write_ok(vm, "managed_remote_peers", f"{peer_v6_a},{peer_v6_b}")
        assert _read_param(vm, "managed_remote_peers") == f"{peer_v6_a},{peer_v6_b}\n"
        assert read_module_stat(vm, "config_generation") == 1

        _assert_write_ok(vm, "managed_local_ports", "\n")
        assert _read_param(vm, "managed_local_ports") == "\n"
        assert read_module_stat(vm, "config_generation") == 2

        probe_a = make_netns_output_probe(vm, NS_A, [(NS6_ADDR_A, src_port, NS6_ADDR_B, dst_port)])
        try:
            run_ping_pong(vm, NS6_ADDR_A, NS6_ADDR_B, src_port, dst_port)
            assert probe_a.packets(vm, probe_comment("udp", NS6_ADDR_A, src_port, NS6_ADDR_B, dst_port)) == 0
            assert probe_a.packets(vm, probe_comment("tcp", NS6_ADDR_A, src_port, NS6_ADDR_B, dst_port)) > 0
        finally:
            probe_a.cleanup(vm)
    finally:
        cleanup_netns_topology(vm)


def test_hot_reload_preserves_retained_flow_zero_disruption(phantun_module, vm):
    kept_a, removed_a = PORTS_A
    kept_b, removed_b = PORTS_B

    phantun_module.load(
        managed_netns="all",
        managed_local_ports=f"{kept_a},{kept_b},{removed_a},{removed_b}",
        managed_remote_peers=(
            f"{NS_ADDR_A}:{kept_a},{NS_ADDR_B}:{kept_b},"
            f"{NS_ADDR_A}:{removed_a},{NS_ADDR_B}:{removed_b}"
        ),
    )
    ensure_netns_topology(vm)

    try:
        # Establish both the kept flow and a second flow that will be removed.
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, kept_a, kept_b)
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, removed_a, removed_b)

        # Wait until both flows are established in both namespaces (4 flow entries).
        wait_for_flows_current(vm, 4, timeout=10, reason="establish kept and removed flows")
        stats_before = read_module_stats(vm)

        # Remove the second peer pair while keeping the first pair intact.
        _assert_write_ok(vm, "managed_remote_peers", f"{NS_ADDR_A}:{kept_a},{NS_ADDR_B}:{kept_b}")
        _assert_write_ok(vm, "managed_local_ports", f"{kept_a},{kept_b}")

        # Removed flow is torn down synchronously; kept flow (2 entries across NS_A/NS_B) remains.
        stats_after_reload = read_module_stats(vm)
        assert stats_after_reload["flows_current"] == 2
        assert stats_after_reload["rst_sent"] >= stats_before["rst_sent"] + 2
        assert stats_after_reload["config_generation"] == 2

        # Continue bidirectional exchange on the kept flow's existing Fake-TCP session.
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, kept_a, kept_b)

        # Confirm zero reconnection: flows_created and flows_established did not increase.
        stats_final = read_module_stats(vm)
        assert stats_final["flows_created"] == stats_before["flows_created"]
        assert stats_final["flows_established"] == stats_before["flows_established"]
        assert stats_final["flows_current"] == 2
    finally:
        cleanup_netns_topology(vm)


def test_hot_reload_tears_down_removed_peer_and_port_with_rst(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    kept_port = PORTS_A[1]

    phantun_module.load(
        managed_netns="all",
        managed_local_ports=f"{src_port},{dst_port},{kept_port}",
        managed_remote_peers=f"{NS_ADDR_A}:{src_port},{NS_ADDR_B}:{dst_port}",
    )
    ensure_netns_topology(vm)
    require_nft_or_skip(vm)

    rst_probe_a = make_netns_output_flag_probe(
        vm,
        NS_A,
        [
            {
                "src_addr": NS_ADDR_A,
                "dst_addr": NS_ADDR_B,
                "src_port": src_port,
                "dst_port": dst_port,
                "flags_expr": "rst",
                "comment": "hot_reload_rst_a",
            }
        ],
    )
    rst_probe_b = make_netns_output_flag_probe(
        vm,
        NS_B,
        [
            {
                "src_addr": NS_ADDR_B,
                "dst_addr": NS_ADDR_A,
                "src_port": dst_port,
                "dst_port": src_port,
                "flags_expr": "rst",
                "comment": "hot_reload_rst_b",
            }
        ],
    )

    try:
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
        wait_for_flows_current(vm, 2, timeout=10, reason="establish flow before removal")
        stats_before = read_module_stats(vm)
        assert rst_probe_a.packets(vm, "hot_reload_rst_a") == 0
        assert rst_probe_b.packets(vm, "hot_reload_rst_b") == 0

        # Remove the active peer pair by switching managed_remote_peers to an unrelated peer.
        _assert_write_ok(vm, "managed_remote_peers", "10.200.99.99:9999")

        # Sysfs write is synchronous: RSTs are already sent and flows_current is 0 on return.
        stats_after = read_module_stats(vm)
        assert stats_after["flows_current"] == 0
        assert stats_after["rst_sent"] >= stats_before["rst_sent"] + 2
        assert stats_after["config_generation"] == 1
        assert rst_probe_a.packets(vm, "hot_reload_rst_a") >= 1
        assert rst_probe_b.packets(vm, "hot_reload_rst_b") >= 1

        # Subsequent traffic on the removed tuple must no longer be hijacked (raw UDP escapes).
        out_probe_a = make_netns_output_probe(
            vm,
            NS_A,
            [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)],
            udp_action="accept",
        )
        try:
            res = run_netns_scenario(
                vm,
                NS_A,
                "send_many",
                {
                    "bind_addr": NS_ADDR_A,
                    "bind_port": src_port,
                    "target_addr": NS_ADDR_B,
                    "target_port": dst_port,
                    "payloads": ["post-removal-raw-udp"],
                },
            )
            assert_completed(res, "post-removal raw UDP send")
            assert out_probe_a.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            assert out_probe_a.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
        finally:
            out_probe_a.cleanup(vm)
    finally:
        rst_probe_a.cleanup(vm)
        rst_probe_b.cleanup(vm)
        cleanup_netns_topology(vm)


def test_hot_reload_tears_down_removed_local_port_with_rst(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    kept_port = PORTS_A[1]

    phantun_module.load(
        managed_netns="all",
        managed_local_ports=f"{src_port},{dst_port},{kept_port}",
    )
    ensure_netns_topology(vm)
    require_nft_or_skip(vm)

    rst_probe_a = make_netns_output_flag_probe(
        vm,
        NS_A,
        [
            {
                "src_addr": NS_ADDR_A,
                "dst_addr": NS_ADDR_B,
                "src_port": src_port,
                "dst_port": dst_port,
                "flags_expr": "rst",
                "comment": "hot_reload_local_port_rst_a",
            }
        ],
    )
    rst_probe_b = make_netns_output_flag_probe(
        vm,
        NS_B,
        [
            {
                "src_addr": NS_ADDR_B,
                "dst_addr": NS_ADDR_A,
                "src_port": dst_port,
                "dst_port": src_port,
                "flags_expr": "rst",
                "comment": "hot_reload_local_port_rst_b",
            }
        ],
    )

    try:
        assert _read_param(vm, "managed_remote_peers") == "\n"
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
        wait_for_flows_current(vm, 2, timeout=10, reason="establish flow before local port removal")
        stats_before = read_module_stats(vm)
        assert rst_probe_a.packets(vm, "hot_reload_local_port_rst_a") == 0
        assert rst_probe_b.packets(vm, "hot_reload_local_port_rst_b") == 0

        # Remove the active session ports while keeping an unrelated local port.
        _assert_write_ok(vm, "managed_local_ports", f"{kept_port}")

        # Sysfs write is synchronous: RSTs are already sent and flows_current is 0 on return.
        stats_after = read_module_stats(vm)
        assert stats_after["flows_current"] == 0
        assert stats_after["rst_sent"] >= stats_before["rst_sent"] + 2
        assert stats_after["config_generation"] == 1
        assert rst_probe_a.packets(vm, "hot_reload_local_port_rst_a") >= 1
        assert rst_probe_b.packets(vm, "hot_reload_local_port_rst_b") >= 1

        # Subsequent traffic on the removed tuple must no longer be hijacked (raw UDP escapes).
        out_probe_a = make_netns_output_probe(
            vm,
            NS_A,
            [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)],
            udp_action="accept",
        )
        try:
            res = run_netns_scenario(
                vm,
                NS_A,
                "send_many",
                {
                    "bind_addr": NS_ADDR_A,
                    "bind_port": src_port,
                    "target_addr": NS_ADDR_B,
                    "target_port": dst_port,
                    "payloads": ["post-local-port-removal-raw-udp"],
                },
            )
            assert_completed(res, "post-local-port-removal raw UDP send")
            assert out_probe_a.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            assert out_probe_a.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
        finally:
            out_probe_a.cleanup(vm)
    finally:
        rst_probe_a.cleanup(vm)
        rst_probe_b.cleanup(vm)
        cleanup_netns_topology(vm)


def test_hot_reload_rejects_invalid_inputs_atomically(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    initial_ports = f"{src_port},{dst_port}"
    initial_peers = f"{NS_ADDR_A}:{src_port},{NS_ADDR_B}:{dst_port}"

    phantun_module.load(
        managed_netns="all",
        ip_families="ipv4",
        managed_local_ports=initial_ports,
        managed_remote_peers=initial_peers,
    )
    ensure_netns_topology(vm)

    try:
        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
        wait_for_flows_current(vm, 2, timeout=10, reason="establish flow before invalid writes")
        stats_before = read_module_stats(vm)

        # Invalid local_ports inputs: out-of-range, non-numeric, empty tokens, >64 entries.
        too_many_ports = ",".join(str(10000 + i) for i in range(65))
        for bad_ports in (
            "0",
            "65536",
            "abc",
            f"{src_port},",
            f",{src_port}",
            f"{src_port},,{dst_port}",
            too_many_ports,
        ):
            _assert_write_einval(vm, "managed_local_ports", bad_ports)

        # Invalid remote_peers inputs: malformed, unbracketed IPv6, IPv6 when ipv4-only,
        # empty comma tokens, >64 entries.
        too_many_peers = ",".join(f"10.200.0.2:{20000 + i}" for i in range(65))
        for bad_peers in (
            "not-an-ip",
            "10.200.0.2:0",
            "10.200.0.2:65536",
            "fd00:200::2:3333",
            "[fd00:200::2]:3333",
            f"{NS_ADDR_A}:{src_port},",
            f",{NS_ADDR_A}:{src_port}",
            f"{NS_ADDR_A}:{src_port},,{NS_ADDR_B}:{dst_port}",
            too_many_peers,
        ):
            _assert_write_einval(vm, "managed_remote_peers", bad_peers)

        # Verify old config, generation, and live flows are completely untouched.
        assert _read_param(vm, "managed_local_ports") == initial_ports + "\n"
        assert _read_param(vm, "managed_remote_peers") == initial_peers + "\n"
        stats_mid = read_module_stats(vm)
        assert stats_mid["config_generation"] == 0
        assert stats_mid["flows_current"] == 2
        assert stats_mid["rst_sent"] == stats_before["rst_sent"]
    finally:
        cleanup_netns_topology(vm)


def _run_tcp_echo(vm, server_addr, client_addr, server_port, payload="tcp-passthrough-ok", client_port=0):
    ready_file = f"/tmp/phantun-tcp-ready-{server_port}"
    server_proc = spawn_netns_scenario(
        vm,
        NS_B,
        "tcp_echo_server",
        {
            "bind_addr": server_addr,
            "bind_port": server_port,
            "ready_file": ready_file,
            "timeout_sec": 5,
        },
    )
    try:
        client_cfg = {
            "target_addr": server_addr,
            "target_port": server_port,
            "payload": payload,
            "ready_file": ready_file,
            "timeout_sec": 5,
        }
        if client_port:
            client_cfg["bind_addr"] = client_addr
            client_cfg["bind_port"] = client_port
        client_res = run_netns_scenario(vm, NS_A, "tcp_echo_client", client_cfg)
        server_res = server_proc.communicate(timeout=10)
    except Exception:
        server_proc.terminate()
        raise
    finally:
        vm.run(["rm", "-f", ready_file], check=False)

    assert_completed(client_res, "tcp_echo_client")
    assert parse_guest_json(client_res.stdout, "tcp_echo_client")["reply"] == payload
    assert_completed(server_res, "tcp_echo_server")
    assert parse_guest_json(server_res.stdout, "tcp_echo_server")["received"] == payload


def test_hot_reload_zero_selector_passthrough_inject_and_clear_peer_only(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    peers_val = f"{NS_ADDR_A}:{src_port},{NS_ADDR_B}:{dst_port}"

    phantun_module.load(managed_netns="all")
    ensure_netns_topology(vm)
    require_nft_or_skip(vm)

    try:
        assert _read_param(vm, "managed_local_ports") == "\n"
        assert _read_param(vm, "managed_remote_peers") == "\n"
        stats_init = read_module_stats(vm)
        assert stats_init["config_generation"] == 0

        # Idle 0-selector state passes both UDP and TCP straight through.
        out_probe = make_netns_output_probe(
            vm,
            NS_A,
            [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)],
            udp_action="accept",
        )
        try:
            run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
            assert out_probe.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            assert out_probe.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
        finally:
            out_probe.cleanup(vm)

        stats_idle = read_module_stats(vm)
        assert stats_idle["udp_raw_inbound_dropped"] == 0
        assert stats_idle["flows_created"] == 0

        _run_tcp_echo(vm, NS_ADDR_B, NS_ADDR_A, dst_port, client_port=src_port)

        # Hot-inject remote peers (peer-only mode) and verify fake-TCP translation activates.
        _assert_write_ok(vm, "managed_remote_peers", peers_val + "\n")
        assert _read_param(vm, "managed_remote_peers") == peers_val + "\n"
        assert read_module_stat(vm, "config_generation") == 1

        rst_probe_a = make_netns_output_flag_probe(
            vm,
            NS_A,
            [
                {
                    "src_addr": NS_ADDR_A,
                    "dst_addr": NS_ADDR_B,
                    "src_port": src_port,
                    "dst_port": dst_port,
                    "flags_expr": "rst",
                    "comment": "zero_sel_peer_rst_a",
                }
            ],
        )
        rst_probe_b = make_netns_output_flag_probe(
            vm,
            NS_B,
            [
                {
                    "src_addr": NS_ADDR_B,
                    "dst_addr": NS_ADDR_A,
                    "src_port": dst_port,
                    "dst_port": src_port,
                    "flags_expr": "rst",
                    "comment": "zero_sel_peer_rst_b",
                }
            ],
        )
        try:
            active_probe = make_netns_output_probe(vm, NS_A, [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)])
            try:
                run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
                assert active_probe.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
                assert active_probe.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            finally:
                active_probe.cleanup(vm)

            wait_for_flows_current(vm, 2, timeout=10, reason="establish peer-only flows before clear")
            stats_before = read_module_stats(vm)

            # Clear back to 0-selector idle state: synchronous RST teardown on both sides.
            _assert_write_ok(vm, "managed_remote_peers", "\n")
            stats_after = read_module_stats(vm)
            assert _read_param(vm, "managed_remote_peers") == "\n"
            assert stats_after["flows_current"] == 0
            assert stats_after["rst_sent"] >= stats_before["rst_sent"] + 2
            assert stats_after["config_generation"] == 2
            assert rst_probe_a.packets(vm, "zero_sel_peer_rst_a") >= 1
            assert rst_probe_b.packets(vm, "zero_sel_peer_rst_b") >= 1
        finally:
            rst_probe_a.cleanup(vm)
            rst_probe_b.cleanup(vm)

        # Repeated empty/whitespace clears in 0-selector state are idempotent.
        _assert_write_ok(vm, "managed_remote_peers", "\n")
        assert read_module_stat(vm, "config_generation") == 3
        _assert_write_ok(vm, "managed_local_ports", "   \n")
        assert read_module_stat(vm, "config_generation") == 4

        # Same-tuple UDP and normal TCP pass straight through again.
        post_probe = make_netns_output_probe(
            vm,
            NS_A,
            [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)],
            udp_action="accept",
        )
        try:
            run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
            assert post_probe.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            assert post_probe.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
        finally:
            post_probe.cleanup(vm)

        _run_tcp_echo(vm, NS_ADDR_B, NS_ADDR_A, dst_port, payload="tcp-post-clear-ok", client_port=src_port)
    finally:
        cleanup_netns_topology(vm)


def test_hot_reload_zero_selector_local_only_and_intersection_clear(phantun_module, vm):
    src_port = PORTS_A[0]
    dst_port = PORTS_B[0]
    ports_val = f"{src_port},{dst_port}"
    peers_val = f"{NS_ADDR_A}:{src_port},{NS_ADDR_B}:{dst_port}"

    phantun_module.load(managed_netns="all")
    ensure_netns_topology(vm)
    require_nft_or_skip(vm)

    try:
        # Local-only inject -> flow -> clear to 0-selector.
        _assert_write_ok(vm, "managed_local_ports", ports_val + "\n")
        assert read_module_stat(vm, "config_generation") == 1

        rst_probe_a = make_netns_output_flag_probe(
            vm,
            NS_A,
            [
                {
                    "src_addr": NS_ADDR_A,
                    "dst_addr": NS_ADDR_B,
                    "src_port": src_port,
                    "dst_port": dst_port,
                    "flags_expr": "rst",
                    "comment": "zero_sel_local_rst_a",
                }
            ],
        )
        rst_probe_b = make_netns_output_flag_probe(
            vm,
            NS_B,
            [
                {
                    "src_addr": NS_ADDR_B,
                    "dst_addr": NS_ADDR_A,
                    "src_port": dst_port,
                    "dst_port": src_port,
                    "flags_expr": "rst",
                    "comment": "zero_sel_local_rst_b",
                }
            ],
        )
        try:
            run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
            wait_for_flows_current(vm, 2, timeout=10, reason="establish local-only flows before clear")
            stats_before = read_module_stats(vm)

            _assert_write_ok(vm, "managed_local_ports", "\n")
            stats_after = read_module_stats(vm)
            assert _read_param(vm, "managed_local_ports") == "\n"
            assert stats_after["flows_current"] == 0
            assert stats_after["rst_sent"] >= stats_before["rst_sent"] + 2
            assert stats_after["config_generation"] == 2
            assert rst_probe_a.packets(vm, "zero_sel_local_rst_a") >= 1
            assert rst_probe_b.packets(vm, "zero_sel_local_rst_b") >= 1
        finally:
            rst_probe_a.cleanup(vm)
            rst_probe_b.cleanup(vm)

        post_probe = make_netns_output_probe(
            vm,
            NS_A,
            [(NS_ADDR_A, src_port, NS_ADDR_B, dst_port)],
            udp_action="accept",
        )
        try:
            run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
            assert post_probe.packets(vm, probe_comment("udp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) > 0
            assert post_probe.packets(vm, probe_comment("tcp", NS_ADDR_A, src_port, NS_ADDR_B, dst_port)) == 0
        finally:
            post_probe.cleanup(vm)

        # Intersection mode -> clear remote peers -> clear local ports -> idempotent clear.
        _assert_write_ok(vm, "managed_local_ports", ports_val)
        _assert_write_ok(vm, "managed_remote_peers", peers_val)
        assert read_module_stat(vm, "config_generation") == 4

        run_ping_pong(vm, NS_ADDR_A, NS_ADDR_B, src_port, dst_port)
        wait_for_flows_current(vm, 2, timeout=10, reason="establish intersection flows before clear")

        _assert_write_ok(vm, "managed_remote_peers", "\n")
        assert _read_param(vm, "managed_remote_peers") == "\n"
        assert _read_param(vm, "managed_local_ports") == ports_val + "\n"
        assert read_module_stat(vm, "config_generation") == 5
        assert read_module_stat(vm, "flows_current") == 2

        _assert_write_ok(vm, "managed_local_ports", "\n")
        assert _read_param(vm, "managed_local_ports") == "\n"
        assert read_module_stat(vm, "config_generation") == 6
        assert read_module_stat(vm, "flows_current") == 0

        _assert_write_ok(vm, "managed_remote_peers", "\n")
        assert read_module_stat(vm, "config_generation") == 7
    finally:
        cleanup_netns_topology(vm)


def test_hot_reload_concurrent_writes_serialized(phantun_module, dmesg, vm):
    phantun_module.load(
        managed_netns="all",
        managed_local_ports="2222,3333",
        managed_remote_peers="10.200.0.1:2222,10.200.0.2:3333",
    )
    dmesg.get_new_lines()
    dmesg.clear()

    valid_ports = ["2222,3333", "2222,3333,4444", "2222,5555"]
    valid_peers = [
        "10.200.0.1:2222,10.200.0.2:3333",
        "10.200.0.1:2222,10.200.0.2:4444",
        "10.200.0.1:2222",
    ]
    mixed_ports = ["2222,3333", "invalid", "2222,", "4444,5555"]
    mixed_peers = ["10.200.0.1:2222", "bad-peer", "10.200.0.1:2222,", "10.200.0.2:3333"]

    res = run_guest_scenario(
        vm,
        "hot_reload_stress",
        {
            "iterations": 25,
            "workers": [
                {"path": f"{PARAM_ROOT}/managed_local_ports", "values": valid_ports},
                {"path": f"{PARAM_ROOT}/managed_remote_peers", "values": valid_peers},
                {"path": f"{PARAM_ROOT}/managed_local_ports", "values": mixed_ports},
                {"path": f"{PARAM_ROOT}/managed_remote_peers", "values": mixed_peers},
            ],
        },
        timeout=30,
    )
    assert_completed(res, "hot_reload_stress")
    data = parse_guest_json(res.stdout, "hot_reload_stress stdout")

    expected_valid_ports = set(valid_ports) | {"4444,5555"}
    expected_valid_peers = set(valid_peers) | {"10.200.0.2:3333"}

    assert data["unexpected_errors"] == []
    assert data["succeeded"] > 0
    assert data["failed_einval"] > 0
    assert data["config_generation"] == data["succeeded"]
    assert data["local_ports"] in expected_valid_ports
    assert data["remote_peers"] in expected_valid_peers

    # Verify no kernel oops, BUG, or WARNING appeared during concurrent updates.
    kernel_log = "\n".join(dmesg.get_new_lines())
    for needle in ("BUG:", "Oops:", "WARNING:", "Call Trace:"):
        if needle in kernel_log:
            pytest.fail(f"kernel log contained {needle!r} during concurrent hot-reload:\n{kernel_log}")
