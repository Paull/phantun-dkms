// SPDX-License-Identifier: GPL-2.0-or-later
//
// Copyright (C) 2026 Bin Jin. All Rights Reserved.
#ifndef PHANTUN_H
#define PHANTUN_H

#include "phantun_packet.h"
#include <linux/kernel.h>
#include <linux/rcupdate.h>
#include <linux/types.h>

#define PHANTUN_MODULE_NAME "phantun"
#define PHANTUN_MAX_MANAGED_PORTS 64
#define PHANTUN_MAX_MANAGED_PEERS 64
#define PHANTUN_DEFAULT_HANDSHAKE_TIMEOUT_MS 1000U
#define PHANTUN_DEFAULT_HANDSHAKE_RETRIES 6U
#define PHANTUN_DEFAULT_KEEPALIVE_INTERVAL_SEC 30U
#define PHANTUN_DEFAULT_KEEPALIVE_MISSES 3U
#define PHANTUN_DEFAULT_HARD_IDLE_TIMEOUT_SEC 300U
#define PHANTUN_DEFAULT_REOPEN_GUARD_BYTES 4194304U
#define PHANTUN_MAX_REOPEN_GUARD_BYTES 0x40000000U
#define PHANTUN_DEFAULT_HALF_OPEN_LIMIT 4096U
#define PHANTUN_DEFAULT_REPLACEMENT_QUARANTINE_MS 3000U
#define PHANTUN_DEFAULT_REPLACEMENT_PROTECT_MS 0U
/* The ingress dispatcher runs after IPv4/IPv6 defrag at -400 and before
 * conntrack, handling raw UDP ownership and fake TCP in one hook.
 */
#define PHANTUN_PRE_ROUTING_PRIORITY (-399)
#define PHANTUN_LOCAL_OUT_PRIORITY (-199)
#define PHT_FAMILY_IPV4 BIT(0)
#define PHT_FAMILY_IPV6 BIT(1)

#define pht_pr_err(fmt, ...) pr_err(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)
#define pht_pr_warn(fmt, ...) pr_warn(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)
#define pht_pr_warn_rl(fmt, ...) pr_warn_ratelimited(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)
#define pht_pr_info(fmt, ...) pr_info(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)
#define pht_pr_info_rl(fmt, ...) pr_info_ratelimited(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)
#define pht_pr_debug(fmt, ...) pr_debug(PHANTUN_MODULE_NAME ": " fmt, ##__VA_ARGS__)

enum pht_managed_netns {
    PHT_MANAGED_NETNS_INIT,
    PHT_MANAGED_NETNS_ALL,
};

struct pht_managed_peer {
    struct pht_addr addr;
    __be16 port;
};

/* Immutable once published via RCU; readers dereference a single snapshot so
 * local-port and remote-peer checks never tear across generations.
 */
struct phantun_selector_snapshot {
    u16 local_ports[PHANTUN_MAX_MANAGED_PORTS];
    unsigned int local_ports_count;
    struct pht_managed_peer remote_peers[PHANTUN_MAX_MANAGED_PEERS];
    unsigned int remote_peers_count;
};

struct phantun_config {
    enum pht_managed_netns managed_netns;
    unsigned int enabled_families;
    struct phantun_selector_snapshot __rcu *selectors;
    u16 reserved_local_ports[PHANTUN_MAX_MANAGED_PORTS];
    unsigned int reserved_local_ports_count;
    const char *handshake_request;
    const char *handshake_response;
    unsigned int handshake_request_len;
    unsigned int handshake_response_len;
    unsigned int handshake_timeout_ms;
    unsigned int handshake_retries;
    unsigned int keepalive_interval_sec;
    unsigned int keepalive_misses;
    unsigned int hard_idle_timeout_sec;
    unsigned int reopen_guard_bytes;
    unsigned int half_open_limit;
    unsigned int replacement_quarantine_ms;
    unsigned int replacement_protect_ms;
    unsigned int effective_replacement_protect_ms;
};

/* Non-selector fields are constructed before namespace attachment and stay
 * immutable until all users detach; @selectors is atomically swapped via RCU.
 */
extern struct phantun_config phantun_cfg;
int phantun_config_init(void);
void phantun_config_exit(void);
void phantun_config_enable_runtime(void);
void phantun_config_disable_runtime(void);
u64 phantun_config_generation(void);
bool phantun_selector_snapshot_allows(const struct phantun_selector_snapshot *snap,
                                      __be16 local_port, const struct pht_addr *remote_addr,
                                      __be16 remote_port);

struct pht_flow_table;
struct nf_hook_state;

int phantun_netns_init(void);
void phantun_netns_exit(void);
unsigned int
phantun_netns_invalidate_mismatched_selectors(const struct phantun_selector_snapshot *snap);
struct pht_flow_table *phantun_net_hook_flows(const struct net *net);

unsigned int phantun_local_out(void *priv, struct sk_buff *skb, const struct nf_hook_state *state);
unsigned int phantun_pre_routing(void *priv, struct sk_buff *skb,
                                 const struct nf_hook_state *state);

#endif
