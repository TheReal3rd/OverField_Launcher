/*
 * LD_PRELOAD hook for OverField under Wine.
 *
 * Redirect official domains only (inutan.com, volces.com). Other addresses,
 * including random public IPs, are not rewritten.
 * DNS for those names returns OF_REDIR_HOST. If the URL still uses port 80
 * or 443, connect() only remaps that port when the destination is already
 * this server.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <string.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#ifndef OF_HTTP_PORT
#define OF_HTTP_PORT 21000
#endif
#ifndef OF_GAME_PORT
#define OF_GAME_PORT 11033
#endif
#ifndef OF_REDIR_HOST
#define OF_REDIR_HOST "127.0.0.1"
#endif

static int (*real_connect)(int, const struct sockaddr *, socklen_t) = NULL;
static int (*real_getaddrinfo)(
    const char *, const char *, const struct addrinfo *, struct addrinfo **
) = NULL;
static struct hostent *(*real_gethostbyname)(const char *) = NULL;
static struct in_addr redir_addr;
static int redir_ready = 0;

static void init_real(void) {
    if (!real_connect) {
        real_connect = dlsym(RTLD_NEXT, "connect");
    }
    if (!real_getaddrinfo) {
        real_getaddrinfo = dlsym(RTLD_NEXT, "getaddrinfo");
    }
    if (!real_gethostbyname) {
        real_gethostbyname = dlsym(RTLD_NEXT, "gethostbyname");
    }
    if (!redir_ready) {
        if (inet_pton(AF_INET, OF_REDIR_HOST, &redir_addr) != 1) {
            inet_pton(AF_INET, "127.0.0.1", &redir_addr);
        }
        redir_ready = 1;
    }
}

static int is_http_port(uint16_t port) {
    return port == 80 || port == 443 || port == 8080 || port == 8443
        || port == 18880 || port == 18881 || port == 18882
        || port == OF_HTTP_PORT;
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
        unsigned char a = (unsigned char)s[n - m + i];
        unsigned char b = (unsigned char)suf[i];
        if (a >= 'A' && a <= 'Z')
            a = (unsigned char)(a - 'A' + 'a');
        if (b >= 'A' && b <= 'Z')
            b = (unsigned char)(b - 'A' + 'a');
        if (a != b)
            return 0;
    }
    return 1;
}

/* Official names only. Numeric addresses are not redirected. */
static int is_redirect_hostname(const char *node) {
    if (!node || !*node)
        return 0;
    if (ends_with_ci(node, "inutan.com"))
        return 1;
    if (ends_with_ci(node, "volces.com") || ends_with_ci(node, "volcengineapi.com"))
        return 1;
    return 0;
}

static int is_game_port(uint16_t port) {
    return port == 11001 || port == 21001 || port == OF_GAME_PORT;
}

static void redir_log(const char *line) {
    const char *flag = getenv("OF_REDIR_LOG");
    const char *path;
    FILE *fp;
    if (flag && flag[0] == '0')
        return;
    path = getenv("OF_REDIR_LOG_PATH");
    if (!path || !path[0])
        path = "/tmp/of-redir-connect.log";
    fp = fopen(path, "a");
    if (!fp)
        return;
    fputs(line, fp);
    fputc('\n', fp);
    fclose(fp);
}

static void log_dns(const char *name, const char *service) {
    char dst[INET_ADDRSTRLEN], line[320];
    struct timespec ts;
    struct tm tm;
    clock_gettime(CLOCK_REALTIME, &ts);
    localtime_r(&ts.tv_sec, &tm);
    inet_ntop(AF_INET, &redir_addr, dst, sizeof(dst));
    snprintf(
        line, sizeof(line),
        "%02d:%02d:%02d.%03ld DNS %s:%s -> %s [domain]",
        tm.tm_hour, tm.tm_min, tm.tm_sec, ts.tv_nsec / 1000000L,
        name ? name : "", service ? service : "", dst
    );
    redir_log(line);
}

/* Only adjust the port when DNS already resolved an official domain here. */
static void rewrite_ipv4(struct sockaddr_in *in) {
    uint16_t port;
    if (in->sin_addr.s_addr != redir_addr.s_addr)
        return;
    port = ntohs(in->sin_port);
    if (is_game_port(port) && port != OF_GAME_PORT)
        in->sin_port = htons(OF_GAME_PORT);
    else if (is_http_port(port) && port != OF_HTTP_PORT)
        in->sin_port = htons(OF_HTTP_PORT);
}

int connect(int sockfd, const struct sockaddr *addr, socklen_t addrlen) {
    init_real();
    if (!addr || !real_connect) {
        return real_connect ? real_connect(sockfd, addr, addrlen) : -1;
    }

    if (addr->sa_family == AF_INET && addrlen >= sizeof(struct sockaddr_in)) {
        struct sockaddr_in copy;
        memcpy(&copy, addr, sizeof(copy));
        rewrite_ipv4(&copy);
        return real_connect(sockfd, (struct sockaddr *)&copy, sizeof(copy));
    }

    /* IPv4-mapped IPv6 */
    if (addr->sa_family == AF_INET6 && addrlen >= sizeof(struct sockaddr_in6)) {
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
        return real_connect(sockfd, (struct sockaddr *)&copy6, sizeof(copy6));
    }

    return real_connect(sockfd, addr, addrlen);
}

int getaddrinfo(
    const char *node,
    const char *service,
    const struct addrinfo *hints,
    struct addrinfo **res
) {
    struct addrinfo forced;
    char ip[INET_ADDRSTRLEN];

    init_real();
    if (!real_getaddrinfo)
        return EAI_FAIL;
    if (!is_redirect_hostname(node))
        return real_getaddrinfo(node, service, hints, res);

    log_dns(node, service);
    inet_ntop(AF_INET, &redir_addr, ip, sizeof(ip));
    memset(&forced, 0, sizeof(forced));
    if (hints)
        forced = *hints;
    forced.ai_family = AF_INET;
    forced.ai_flags |= AI_NUMERICHOST;
    return real_getaddrinfo(ip, service, &forced, res);
}

struct hostent *gethostbyname(const char *name) {
    static struct hostent he;
    static char *aliases[1];
    static char *addr_list[2];
    static char addr_buf[4];
    static char namebuf[256];

    init_real();
    if (!is_redirect_hostname(name))
        return real_gethostbyname ? real_gethostbyname(name) : NULL;

    log_dns(name, "");
    strncpy(namebuf, name, sizeof(namebuf) - 1);
    namebuf[sizeof(namebuf) - 1] = 0;
    memcpy(addr_buf, &redir_addr, 4);
    aliases[0] = NULL;
    addr_list[0] = addr_buf;
    addr_list[1] = NULL;
    he.h_name = namebuf;
    he.h_aliases = aliases;
    he.h_addrtype = AF_INET;
    he.h_length = 4;
    he.h_addr_list = addr_list;
    return &he;
}
