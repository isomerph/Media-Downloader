"""Which route a download takes: direct, or through a proxy, and what happens when that route fails (no Qt).

Four policies:

* ``direct``         never use a proxy.
* ``required``       only through a proxy; never falls back to a direct connection (the real address must not
                     leak by accident). No proxy available means the download fails with a clear message.
* ``prefer_direct``  direct first; after a failed direct attempt, through a proxy.
* ``prefer_proxy``   through a proxy first (each proxy of the group once); then direct.

Rules, one per line, pick the policy (and optionally a proxy group) per site::

    example.com = required
    video.example.org = prefer_proxy via http://p1:8080, socks5://p2:1080
    intranet.local = direct

The most specific site wins, and a rule covers the site's subdomains. Without ``via`` the proxies of the proxy
box are used. Health scoring only orders the proxies inside a group (``ProxyPool``); it never changes the policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from core.net.proxy_pool import mask_proxy, parse_proxy_list

POLICIES = ("direct", "required", "prefer_direct", "prefer_proxy")
DEFAULT_POLICY = "auto"  # a configured proxy is required (as it always was); no proxy means direct
POLICY_LABELS = {
    "direct": "Direct only",
    "required": "Proxy required",
    "prefer_direct": "Direct, then proxy",
    "prefer_proxy": "Proxy, then direct",
}


class ProxyRequiredError(Exception):
    """The policy says "proxy required" and no proxy is available, so nothing may be sent."""


@dataclass(frozen=True)
class Rule:
    site: str
    policy: str
    proxies: tuple[str, ...] = ()


@dataclass
class RouteState:
    """What already went wrong for one download (kept on the queue item)."""

    direct_failures: int = 0
    proxy_failures: int = 0


@dataclass
class Route:
    proxy: str | None  # None = a direct connection
    policy: str
    reason: str
    group: tuple[str, ...] = field(default=())

    def describe(self) -> str:
        where = "direct connection" if self.proxy is None else f"proxy {mask_proxy(self.proxy)}"
        return f"Route: {where} ({self.reason})"


def normalize_policy(value, default: str = DEFAULT_POLICY) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return text if text in POLICIES or text == "auto" else default


def parse_rules(text) -> tuple[list[Rule], list[str]]:
    """Split the rules box into (usable rules, rejected lines)."""
    if not isinstance(text, str):
        return [], []
    rules: list[Rule] = []
    bad: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        site, sep, rest = line.partition("=")
        site = site.strip().lower().lstrip(".")
        if not sep or not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", site or "!"):
            bad.append(raw.strip())
            continue
        policy_text, _, via = rest.strip().partition(" via ")
        policy = normalize_policy(policy_text, "")
        if policy == "auto":
            policy = ""
        proxies: list[str] = []
        if via.strip():
            proxies, rejected = parse_proxy_list(via)
            if rejected or not proxies:
                bad.append(raw.strip())
                continue
        if not policy or (policy == "direct" and proxies):
            bad.append(raw.strip())
            continue
        rules.append(Rule(site, policy, tuple(proxies)))
    return rules, bad


def find_rule(rules: list[Rule], url_or_host: str) -> Rule | None:
    """The most specific rule for the site (a rule for example.com also covers www.example.com)."""
    host = url_or_host.lower()
    if "://" in host:
        try:
            host = (urlsplit(url_or_host).hostname or "").lower()
        except ValueError:
            return None
    best: Rule | None = None
    for rule in rules:
        if host == rule.site or host.endswith("." + rule.site):
            if best is None or len(rule.site) > len(best.site):
                best = rule
    return best


def resolve(url: str, rules: list[Rule], default_policy: str, override: str = "") -> tuple[str, tuple[str, ...], str]:
    """(policy, proxies of the rule's own group or () for "the proxy box", why) for this link.

    A per-download override beats a rule, and a rule beats the global default."""
    if override:
        policy = normalize_policy(override, "")
        if policy and policy != "auto":
            rule = find_rule(rules, url)
            return policy, (rule.proxies if rule else ()), "set for this download"
    rule = find_rule(rules, url)
    if rule:
        return rule.policy, rule.proxies, f"rule for {rule.site}"
    return normalize_policy(default_policy), (), "default policy"


def choose(policy: str, candidates: list[str], state: RouteState, pick, why: str) -> Route:
    """The route for the next attempt. ``pick`` takes a proxy from the (health-ordered) candidates."""
    label = POLICY_LABELS[policy].lower()
    reason = f"{label}; {why}"
    if policy == "direct":
        return Route(None, policy, reason)
    if policy == "required":
        if not candidates:
            raise ProxyRequiredError("A proxy is required for this download but none is set up, so it was not started.")
        return Route(pick(), policy, reason, tuple(candidates))
    if policy == "prefer_direct":
        if state.direct_failures == 0 or not candidates:
            return Route(None, policy, reason + ("" if candidates else "; no proxy set up"))
        return Route(pick(), policy, reason + "; the direct attempt failed", tuple(candidates))
    # prefer_proxy
    if candidates and state.proxy_failures < len(candidates):
        return Route(pick(), policy, reason, tuple(candidates))
    why_direct = "no proxy set up" if not candidates else "every proxy failed"
    return Route(None, policy, f"{reason}; {why_direct}")


def route_allowed(policy: str, proxy: str | None) -> bool:
    """False when a remembered route would break the policy (a direct route under "required", a proxy under
    "direct"): such a route is never reused on resume."""
    if policy == "required":
        return proxy is not None
    if policy == "direct":
        return proxy is None
    return True
