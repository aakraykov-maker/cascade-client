"""Stage 7 bypass list validator. No app, helper, or TUN."""

from __future__ import annotations

import ipaddress

from bypass_rules import (
    normalize_cidr,
    normalize_domain,
    split_entries,
    validate_cidr_list,
    validate_domain_list,
)
from engine import TUN_IPV6_ULA, tun_network

_DOMAIN_REASONS = {
    "empty",
    "ip_literal",
    "localhost",
    "bad_label",
    "too_long",
    "idna",
    "too_many",
}
_CIDR_REASONS = {
    "empty",
    "bad_cidr",
    "default_route",
    "prefix_too_wide",
    "special_address",
    "overlap_tun",
    "too_many",
}


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _domain(raw: str) -> str:
    suffix, reason = normalize_domain(raw)
    expect(reason is None and suffix is not None, f"domain accept {raw!r} ({reason})")
    assert suffix is not None
    return suffix


def _domain_reject(raw: str, code: str) -> None:
    suffix, reason = normalize_domain(raw)
    expect(suffix is None and reason == code, f"domain {raw!r} -> {reason}, want {code}")


def _cidr(raw: str) -> str:
    cidr, reason = normalize_cidr(raw)
    expect(reason is None and cidr is not None, f"cidr accept ({reason})")
    assert cidr is not None
    return cidr


def _cidr_reject(raw: str, code: str) -> None:
    cidr, reason = normalize_cidr(raw)
    expect(cidr is None and reason == code, f"cidr -> {reason}, want {code}")


def _long_name(last: int) -> str:
    return ".".join(("a" * 63, "b" * 63, "c" * 63, "d" * last))


def _check_domains() -> None:
    expect(_domain("example.ru") == "example.ru", "plain suffix")
    expect(_domain("*.example.ru") == "example.ru", "wildcard suffix")
    expect(_domain(".example.ru") == "example.ru", "leading dot")
    expect(_domain("https://Example.RU:443/a") == "example.ru", "url form")
    expect(_domain("example.ru.") == "example.ru", "trailing dot")
    expect(_domain("*.*.example.ru") == "example.ru", "repeated wildcard")
    expect(_domain("..example.ru") == "example.ru", "repeated leading dots")
    puny = _domain("пример.рф")
    expect(puny == "xn--e1afmkfd.xn--p1ai", "idna punycode")
    expect(_domain("https://ПРИМЕР.РФ:443/path") == puny, "idna url form")

    _domain_reject("", "empty")
    _domain_reject("   ", "empty")
    _domain_reject("https://", "empty")
    _domain_reject("*.", "empty")
    _domain_reject("1.2.3.4", "ip_literal")
    _domain_reject("https://1.2.3.4/a", "ip_literal")
    _domain_reject("2001:db8::1", "ip_literal")
    _domain_reject("[2001:db8::1]", "ip_literal")
    _domain_reject("localhost", "localhost")
    _domain_reject("*.localhost", "localhost")
    _domain_reject("foo.localhost", "localhost")
    _domain_reject("a.LocalHost", "localhost")
    _domain_reject("ex_ample.ru", "bad_label")
    _domain_reject("-example.ru", "bad_label")
    _domain_reject("foo.-example.ru", "bad_label")
    _domain_reject("a..b.ru", "bad_label")
    _domain_reject("example", "bad_label")
    exact = _long_name(61)
    expect(len(exact) == 253, "253-char fixture")
    expect(_domain(exact) == exact, "253 chars accepted")
    longer = _long_name(62)
    expect(len(longer) == 254, "254-char fixture")
    _domain_reject(longer, "too_long")
    _domain_reject("bad\uFFFDlabel.ru", "idna")

    accepted, rejected = validate_domain_list(
        [
            "example.ru",
            "*.example.ru",
            "https://Example.RU:443/a",
            "b.ru",
            "",
            "1.2.3.4",
            "localhost",
        ]
    )
    expect(accepted == ["example.ru", "b.ru"], "domain list order and duplicates")
    expect(
        rejected
        == [
            ("", "empty"),
            ("1.2.3.4", "ip_literal"),
            ("localhost", "localhost"),
        ],
        "domain list rejects",
    )
    expect(all(code in _DOMAIN_REASONS for _, code in rejected), "domain reason codes")

    many = [f"d{i}.example" for i in range(513)]
    accepted, rejected = validate_domain_list(many + ["d0.example", "has_underscore.ru"])
    expect(accepted == many[:512], "512 unique domains")
    expect(
        rejected == [("d512.example", "too_many"), ("has_underscore.ru", "bad_label")],
        "513th domain too_many, duplicate dropped, invalid kept",
    )


def _check_cidrs() -> None:
    expect(_cidr("1.2.3.4") == "1.2.3.4/32", "bare ipv4")
    expect(_cidr("  8.8.8.8  ") == "8.8.8.8/32", "trimmed bare ipv4")
    expect(_cidr("2001:db8::1") == "2001:db8::1/128", "bare ipv6")
    expect(_cidr("2001:DB8::1") == "2001:db8::1/128", "ipv6 compressed lowercase")
    expect(_cidr("10.1.2.3/24") == "10.1.2.0/24", "host bits cleared")
    expect(_cidr("10.0.0.0/8") == "10.0.0.0/8", "ipv4 /8 allowed")
    expect(_cidr("2001::/16") == "2001::/16", "ipv6 /16 allowed")
    expect(_cidr("192.168.0.0/16") == "192.168.0.0/16", "private lan allowed")

    _cidr_reject("", "empty")
    _cidr_reject("   ", "empty")
    _cidr_reject("not-a-cidr", "bad_cidr")
    _cidr_reject("1.2.3.4/33", "bad_cidr")
    _cidr_reject("0.0.0.0/0", "default_route")
    _cidr_reject("::/0", "default_route")
    _cidr_reject("10.0.0.0/7", "prefix_too_wide")
    _cidr_reject("2001:db8::/15", "prefix_too_wide")
    _cidr_reject("127.0.0.1", "special_address")
    _cidr_reject("127.0.0.0/8", "special_address")
    _cidr_reject("::1", "special_address")
    _cidr_reject("224.0.0.1", "special_address")
    _cidr_reject("ff02::1", "special_address")
    _cidr_reject("169.254.1.1", "special_address")
    _cidr_reject("fe80::1", "special_address")
    _cidr_reject("0.0.0.0", "special_address")
    _cidr_reject("::", "special_address")
    _cidr_reject("0.0.0.0/31", "special_address")
    _cidr_reject("0.0.0.0/8", "special_address")
    _cidr_reject("169.254.0.0/16", "special_address")
    _cidr_reject("169.254.0.0/15", "special_address")
    _cidr_reject("::/127", "special_address")
    _cidr_reject("::/64", "special_address")
    _cidr_reject("::/16", "special_address")
    _cidr_reject("0.0.0.0/7", "prefix_too_wide")
    _cidr_reject("::/15", "prefix_too_wide")

    expect(_cidr("192.0.2.1") == "192.0.2.1/32", "documentation address allowed")
    expect(_cidr("203.0.113.0/24") == "203.0.113.0/24", "documentation prefix allowed")
    expect(_cidr("0.0.0.1") == "0.0.0.1/32", "host beside unspecified allowed")
    expect(_cidr("169.252.0.0/15") == "169.252.0.0/15", "prefix beside link-local allowed")

    net4 = tun_network()
    host4 = next(iter(net4.hosts()))
    iface6 = ipaddress.ip_interface(TUN_IPV6_ULA)
    net6 = iface6.network
    tun_inputs = [
        str(net4),
        f"{host4}/32",
        str(net4.supernet(new_prefix=24)),
        str(net6),
        f"{iface6.ip}/128",
        str(net6.supernet(new_prefix=64)),
    ]
    for raw in tun_inputs:
        _cidr_reject(raw, "overlap_tun")

    mapped_host = host4.ipv6_mapped
    _cidr_reject(f"{mapped_host}/128", "overlap_tun")
    mapped_net = net4.network_address.ipv6_mapped
    _cidr_reject(f"{mapped_net}/{96 + net4.prefixlen}", "overlap_tun")
    _cidr_reject("::ffff:0:0/96", "overlap_tun")
    _cidr_reject("::ffff:127.0.0.1/128", "special_address")
    _cidr_reject("::ffff:0.0.0.0/128", "special_address")
    _cidr_reject("::ffff:169.254.1.1/128", "special_address")
    _cidr_reject("::ffff:224.0.0.1/128", "special_address")
    for raw_v4 in ("0.0.0.0/31", "0.0.0.0/8", "169.254.0.0/15"):
        embedded = ipaddress.ip_network(raw_v4)
        mapped = f"{embedded.network_address.ipv6_mapped}/{96 + embedded.prefixlen}"
        _cidr_reject(mapped, "special_address")
    doc_mapped = ipaddress.ip_network("::ffff:192.0.2.1")
    expect(_cidr(str(doc_mapped)) == str(doc_mapped), "mapped documentation allowed")

    accepted, rejected = validate_cidr_list(
        ["1.2.3.4", "1.2.3.4/32", "2001:DB8::1", "0.0.0.0/0", ""]
    )
    expect(accepted == ["1.2.3.4/32", "2001:db8::1/128"], "cidr list order and duplicates")
    expect(
        rejected == [("0.0.0.0/0", "default_route"), ("", "empty")],
        "cidr list rejects",
    )
    expect(all(code in _CIDR_REASONS for _, code in rejected), "cidr reason codes")

    many = [f"11.{i // 65536}.{(i // 256) % 256}.{i % 256}" for i in range(513)]
    accepted, rejected = validate_cidr_list(many + ["11.0.0.0/32", "nope"])
    expect(accepted == [f"{item}/32" for item in many[:512]], "512 unique cidrs")
    expect(
        rejected == [(many[512], "too_many"), ("nope", "bad_cidr")],
        "513th cidr too_many, duplicate dropped, invalid kept",
    )


def _check_split() -> None:
    expect(split_entries("a.ru, b.ru\nc.ru") == ["a.ru", "b.ru", "c.ru"], "split commas and newlines")
    expect(split_entries(" a.ru ,, b.ru\r\n\nc.ru ") == ["a.ru", "b.ru", "c.ru"], "split trims and drops empties")
    expect(split_entries("") == [], "split empty")
    expect(split_entries("1.2.3.4, localhost") == ["1.2.3.4", "localhost"], "split does not validate")


def main() -> int:
    _check_split()
    _check_domains()
    _check_cidrs()
    print("bypass rules stage7 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
