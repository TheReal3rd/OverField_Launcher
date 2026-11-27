/*
 * Windows Winsock connect / WSAConnect / GetAddrInfo hook for OverField.
 *
 * Same rules as redir_connect.c (Linux LD_PRELOAD). See that file for strategy.
 *
 * Build: tools\build_redir_win.bat
 */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <ctype.h>

#pragma comment(lib, "ws2_32.lib")

#ifndef OF_HTTP_PORT
#define OF_HTTP_PORT 21000
#endif
#ifndef OF_GAME_PORT
#define OF_GAME_PORT 11033
#endif
#ifndef OF_REDIR_HOST
#define OF_REDIR_HOST "127.0.0.1"
#endif

typedef int (WSAAPI *connect_fn)(SOCKET, const struct sockaddr *, int);
typedef int (WSAAPI *WSAConnect_fn)(
    SOCKET, const struct sockaddr *, int, LPWSABUF, LPWSABUF, LPQOS, LPQOS);
typedef INT (WSAAPI *GetAddrInfoA_fn)(
    PCSTR, PCSTR, const ADDRINFOA *, PADDRINFOA *);
typedef INT (WSAAPI *GetAddrInfoW_fn)(
    PCWSTR, PCWSTR, const ADDRINFOW *, PADDRINFOW *);

static connect_fn real_connect = NULL;
static WSAConnect_fn real_WSAConnect = NULL;
static GetAddrInfoA_fn real_GetAddrInfoA = NULL;
static GetAddrInfoW_fn real_GetAddrInfoW = NULL;
static struct in_addr redir_addr;
static int redir_ready = 0;
static BYTE connect_tramp[32];
static BYTE wsaconnect_tramp[32];
static BYTE getaddrinfoa_tramp[32];
static BYTE getaddrinfow_tramp[32];
static void *connect_gate = NULL;
static void *wsaconnect_gate = NULL;
static void *getaddrinfoa_gate = NULL;
static void *getaddrinfow_gate = NULL;

static void init_redir(void) {
    if (redir_ready)
        return;
    if (InetPtonA(AF_INET, OF_REDIR_HOST, &redir_addr) != 1)
        InetPtonA(AF_INET, "127.0.0.1", &redir_addr);
    redir_ready = 1;
}

static int ipv4_eq(struct in_addr a, const char *dotted) {
    struct in_addr b;
    if (InetPtonA(AF_INET, dotted, &b) != 1)
        return 0;
    return a.s_addr == b.s_addr;
}

static int is_loopback(struct in_addr a) {
    uint32_t n = ntohl(a.s_addr);
    return (n & 0xff000000u) == 0x7f000000u;
}

static int is_local_or_private(struct in_addr a) {
    uint32_t n = ntohl(a.s_addr);
    if ((n & 0xff000000u) == 0x7f000000u)
        return 1;
    if ((n & 0xff000000u) == 0x0a000000u)
        return 1;
    if ((n & 0xfff00000u) == 0xac100000u)
        return 1;
    if ((n & 0xffff0000u) == 0xc0a80000u)
        return 1;
    if ((n & 0xffff0000u) == 0xa9fe0000u)
        return 1;
    if (a.s_addr == 0)
        return 1;
    if (a.s_addr == redir_addr.s_addr)
        return 1;
    return 0;
}

static int is_known_official_ip(struct in_addr a) {
    return ipv4_eq(a, "150.5.132.155")
        || ipv4_eq(a, "150.5.131.114")
        || ipv4_eq(a, "14.103.224.57")
        || ipv4_eq(a, "14.103.174.123")
        || ipv4_eq(a, "14.103.229.200")
        || ipv4_eq(a, "14.103.224.74")
        || ipv4_eq(a, "14.103.252.220")
        || ipv4_eq(a, "43.167.182.21")
        || ipv4_eq(a, "23.90.178.71")
        || ipv4_eq(a, "36.150.251.10")
        || ipv4_eq(a, "36.150.251.100")
        || ipv4_eq(a, "36.150.251.11")
        || ipv4_eq(a, "36.150.251.12")
        || ipv4_eq(a, "192.168.18.178");
}

static int is_http_port(uint16_t port) {
    return port == 80 || port == 443 || port == 8080 || port == 8443
        || port == 18880 || port == 18881 || port == 18882
        || port == OF_HTTP_PORT;
}

static int is_game_port(uint16_t port) {
    return port == 11001 || port == 11033 || port == 21001
        || port == OF_GAME_PORT;
}

static int ends_with_ci(const char *s, const char *suf) {
    size_t n, m, i;
    if (!s || !suf)
        return 0;
    n = strlen(s);
    m = strlen(suf);
    if (n < m)
        return 0;
    for (i = 0; i < m; i++) {
        if (tolower((unsigned char)s[n - m + i]) != tolower((unsigned char)suf[i]))
            return 0;
    }
    return 1;
}

static int is_redirect_hostname_a(const char *node) {
    if (!node || !*node)
        return 0;
    if (ends_with_ci(node, ".inutan.com") || ends_with_ci(node, "inutan.com"))
        return 1;
    if (ends_with_ci(node, ".volces.com") || ends_with_ci(node, "volces.com"))
        return 1;
    if (ends_with_ci(node, ".volcengineapi.com"))
        return 1;
    return 0;
}

static int is_redirect_hostname_w(const wchar_t *node) {
    char buf[512];
    size_t i;
    if (!node)
        return 0;
    for (i = 0; i + 1 < sizeof(buf) && node[i]; i++) {
        wchar_t c = node[i];
        if (c > 127)
            return 0;
        buf[i] = (char)c;
    }
    buf[i] = 0;
    return is_redirect_hostname_a(buf);
}

/* Port fixup only. The address changes in DNS, for official domains. */
static void rewrite_ipv4(struct sockaddr_in *in) {
    uint16_t port;
    if (in->sin_addr.s_addr != redir_addr.s_addr)
        return;
    port = ntohs(in->sin_port);
    if (is_game_port(port) && port != OF_GAME_PORT)
        in->sin_port = htons((u_short)OF_GAME_PORT);
    else if (is_http_port(port) && port != OF_HTTP_PORT)
        in->sin_port = htons((u_short)OF_HTTP_PORT);
}

static void rewrite_addr(const struct sockaddr *addr, struct sockaddr_storage *out, int *out_len) {
    if (!addr || !out || !out_len)
        return;
    if (addr->sa_family == AF_INET) {
        struct sockaddr_in copy;
        memcpy(&copy, addr, sizeof(copy));
        rewrite_ipv4(&copy);
        memcpy(out, &copy, sizeof(copy));
        *out_len = (int)sizeof(copy);
        return;
    }
    if (addr->sa_family == AF_INET6) {
        struct sockaddr_in6 copy6;
        memcpy(&copy6, addr, sizeof(copy6));
        if (IN6_IS_ADDR_V4MAPPED(&copy6.sin6_addr)) {
            struct sockaddr_in v4;
            memset(&v4, 0, sizeof(v4));
            v4.sin_family = AF_INET;
            v4.sin_port = copy6.sin6_port;
            memcpy(&v4.sin_addr, &copy6.sin6_addr.s6_addr[12], 4);
            rewrite_ipv4(&v4);
            copy6.sin6_port = v4.sin_port;
            memset(&copy6.sin6_addr, 0, sizeof(copy6.sin6_addr));
            copy6.sin6_addr.s6_addr[10] = 0xff;
            copy6.sin6_addr.s6_addr[11] = 0xff;
            memcpy(&copy6.sin6_addr.s6_addr[12], &v4.sin_addr, 4);
        }
        memcpy(out, &copy6, sizeof(copy6));
        *out_len = (int)sizeof(copy6);
        return;
    }
    memcpy(out, addr, (size_t)(*out_len > 0 ? *out_len : sizeof(struct sockaddr)));
}

#ifdef _WIN64
#define JMP_SIZE 14
static void write_abs_jmp(BYTE *dst, void *target) {
    dst[0] = 0x48;
    dst[1] = 0xB8;
    memcpy(dst + 2, &target, 8);
    dst[10] = 0xFF;
    dst[11] = 0xE0;
}
#else
#define JMP_SIZE 5
static void write_abs_jmp(BYTE *dst, void *target) {
    DWORD rel = (DWORD)((BYTE *)target - (dst + 5));
    dst[0] = 0xE9;
    memcpy(dst + 1, &rel, 4);
}
#endif

static int install_hook(void *target, void *detour, BYTE *saved, void **gate_out) {
    DWORD old_prot;
    BYTE *t = (BYTE *)target;
    BYTE *gate;
    if (!VirtualProtect(t, JMP_SIZE, PAGE_EXECUTE_READWRITE, &old_prot))
        return 0;
    memcpy(saved, t, JMP_SIZE);
    gate = (BYTE *)VirtualAlloc(
        NULL, JMP_SIZE + JMP_SIZE + 16, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE
    );
    if (!gate) {
        VirtualProtect(t, JMP_SIZE, old_prot, &old_prot);
        return 0;
    }
    memcpy(gate, saved, JMP_SIZE);
    write_abs_jmp(gate + JMP_SIZE, t + JMP_SIZE);
    *gate_out = gate;
    write_abs_jmp(t, detour);
    VirtualProtect(t, JMP_SIZE, old_prot, &old_prot);
    FlushInstructionCache(GetCurrentProcess(), t, JMP_SIZE);
    return 1;
}

static int WSAAPI hook_connect(SOCKET s, const struct sockaddr *name, int namelen) {
    struct sockaddr_storage rewritten;
    int new_len = namelen;
    init_redir();
    memset(&rewritten, 0, sizeof(rewritten));
    if (name && namelen > 0) {
        new_len = namelen;
        rewrite_addr(name, &rewritten, &new_len);
        name = (const struct sockaddr *)&rewritten;
        namelen = new_len;
    }
    return ((connect_fn)connect_gate)(s, name, namelen);
}

static int WSAAPI hook_WSAConnect(
    SOCKET s,
    const struct sockaddr *name,
    int namelen,
    LPWSABUF lpCallerData,
    LPWSABUF lpCalleeData,
    LPQOS lpSQOS,
    LPQOS lpGQOS
) {
    struct sockaddr_storage rewritten;
    int new_len = namelen;
    init_redir();
    memset(&rewritten, 0, sizeof(rewritten));
    if (name && namelen > 0) {
        new_len = namelen;
        rewrite_addr(name, &rewritten, &new_len);
        name = (const struct sockaddr *)&rewritten;
        namelen = new_len;
    }
    return ((WSAConnect_fn)wsaconnect_gate)(
        s, name, namelen, lpCallerData, lpCalleeData, lpSQOS, lpGQOS
    );
}

static INT WSAAPI hook_GetAddrInfoA(
    PCSTR pNodeName, PCSTR pServiceName, const ADDRINFOA *pHints, PADDRINFOA *ppResult
) {
    init_redir();
    if (pNodeName && is_redirect_hostname_a(pNodeName))
        pNodeName = OF_REDIR_HOST;
    return ((GetAddrInfoA_fn)getaddrinfoa_gate)(pNodeName, pServiceName, pHints, ppResult);
}

static INT WSAAPI hook_GetAddrInfoW(
    PCWSTR pNodeName, PCWSTR pServiceName, const ADDRINFOW *pHints, PADDRINFOW *ppResult
) {
    static wchar_t redir_w[64];
    init_redir();
    if (pNodeName && is_redirect_hostname_w(pNodeName)) {
        MultiByteToWideChar(CP_UTF8, 0, OF_REDIR_HOST, -1, redir_w, 64);
        pNodeName = redir_w;
    }
    return ((GetAddrInfoW_fn)getaddrinfow_gate)(pNodeName, pServiceName, pHints, ppResult);
}

static void install_hooks(void) {
    HMODULE ws2 = GetModuleHandleA("ws2_32.dll");
    if (!ws2)
        ws2 = LoadLibraryA("ws2_32.dll");
    if (!ws2)
        return;
    init_redir();
    real_connect = (connect_fn)GetProcAddress(ws2, "connect");
    real_WSAConnect = (WSAConnect_fn)GetProcAddress(ws2, "WSAConnect");
    real_GetAddrInfoA = (GetAddrInfoA_fn)GetProcAddress(ws2, "getaddrinfo");
    real_GetAddrInfoW = (GetAddrInfoW_fn)GetProcAddress(ws2, "GetAddrInfoW");
    if (real_connect)
        install_hook((void *)real_connect, (void *)hook_connect, connect_tramp, &connect_gate);
    if (real_WSAConnect)
        install_hook(
            (void *)real_WSAConnect, (void *)hook_WSAConnect, wsaconnect_tramp, &wsaconnect_gate
        );
    if (real_GetAddrInfoA)
        install_hook(
            (void *)real_GetAddrInfoA,
            (void *)hook_GetAddrInfoA,
            getaddrinfoa_tramp,
            &getaddrinfoa_gate
        );
    if (real_GetAddrInfoW)
        install_hook(
            (void *)real_GetAddrInfoW,
            (void *)hook_GetAddrInfoW,
            getaddrinfow_tramp,
            &getaddrinfow_gate
        );
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hinst);
        install_hooks();
    }
    return TRUE;
}
