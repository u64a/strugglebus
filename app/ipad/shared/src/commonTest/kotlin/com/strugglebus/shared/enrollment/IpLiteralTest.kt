package com.strugglebus.shared.enrollment

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class IpLiteralTest {
    @Test
    fun acceptsDottedQuadsAndIpv6TextForms() {
        val valid = listOf(
            "192.0.2.1", "0.0.0.0", "255.255.255.255", "198.51.100.0",
            "2001:db8::1", "2001:DB8::A", "::", "::1", "2001:db8::", "1:2:3:4:5:6:7::", "::2:3:4:5:6:7:8",
            "2001:db8:0:0:0:0:0:1", "2001:0db8:0000:0000:0000:0000:0000:0001", "::ffff:192.0.2.1",
            "2001:db8::192.0.2.1", "0:0:0:0:0:ffff:192.0.2.1", "0000:0000:0000:0000:0000:ffff:255.255.255.255",
        )
        for (ip in valid) assertTrue(IpLiteral.isValid(ip), ip)
    }

    @Test
    fun refusesAnythingButAPlainLiteral() {
        val invalid = listOf(
            "", " ", "192.0.2.1 ", " 192.0.2.1", "192.0.2", "192.0.2.1.", "192.0.2.1.5", "192.0.2.256", "192.0.2.01",
            "192.0.02.1", "1e2.0.2.1", "+1.0.2.1", "-1.0.2.1", "0x7f.0.0.1", "127.1", "2130706433", "192.0.2.1:443",
            "bus.example.test", "localhost",
            ":", ":::", "1:::2", "1::2::3", ":1::", "::1:", "1:2:3:4:5:6:7:8:9", "1:2:3:4:5:6:7", "1:2:3:4:5:6:7:8::",
            "::1:2:3:4:5:6:7:8", "12345::", "2001:db8::g", "[2001:db8::1]", "[2001:db8::1]:443", "2001:db8::1%en0",
            "2001:db8::1/64", "192.0.2.1::", "::192.0.2.1:1", "1:2:3:4:5:6:7:192.0.2.1", "::ffff:192.0.2.256",
            "２001:db8::1", "١٩٢.0.2.1",
        )
        for (ip in invalid) assertFalse(IpLiteral.isValid(ip), ip)
    }
}
