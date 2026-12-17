/*
 * agent.c - tiny TCP command/file agent for the OPENSTEP 4.2 box.
 *
 * Built on the guest with the NeXT cc, runs as an ordinary user:
 *
 *     cc -O -o /tmp/agent agent.c
 *     /tmp/agent 9999 &
 *
 * Protocol (one command per connection, text header line, then
 * optional raw payload):
 *
 *     SH <shell command>\n        -> "S <len>\n" + output bytes
 *     GET <path>\n                -> "S <len>\n" + file bytes
 *     PUT <path> <len>\n<bytes>   -> "S 0\n"
 *     QUIT\n                      -> connection closed
 *
 * Errors come back as "E <message>\n".
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <netinet/in.h>
#include <arpa/inet.h>

static int send_all(int fd, char *buf, int len)
{
    int off, n;

    off = 0;
    while (off < len) {
        n = write(fd, buf + off, len - off);
        if (n <= 0)
            return -1;
        off += n;
    }
    return 0;
}

static void send_err(int c, char *msg)
{
    char h[512];

    sprintf(h, "E %s\n", msg);
    send_all(c, h, strlen(h));
}

static void send_data(int c, char *data, long len)
{
    char h[64];

    sprintf(h, "S %ld\n", len);
    send_all(c, h, strlen(h));
    if (len > 0)
        send_all(c, data, (int)len);
}

static char *slurp_cmd(char *cmd, long *out_len)
{
    FILE *fp;
    char *buf;
    char tmp[4096];
    long len, cap;
    int n;

    buf = 0;
    len = 0;
    cap = 0;
    fp = popen(cmd, "r");
    if (fp == 0)
        return 0;
    while ((n = fread(tmp, 1, sizeof(tmp), fp)) > 0) {
        if (len + n + 1 > cap) {
            cap = (cap > 0) ? cap * 2 : 8192;
            while (cap < len + n + 1)
                cap *= 2;
            buf = (char *)realloc(buf, (unsigned)cap);
            if (buf == 0) {
                pclose(fp);
                return 0;
            }
        }
        memcpy(buf + len, tmp, n);
        len += n;
    }
    pclose(fp);
    if (buf == 0)
        buf = (char *)malloc(1);
    if (buf != 0)
        buf[len] = 0;
    *out_len = len;
    return buf;
}

static void do_get(int c, char *path)
{
    int fd;
    struct stat st;
    char *buf;
    long len, got;

    fd = open(path, O_RDONLY);
    if (fd < 0) {
        send_err(c, "cannot open");
        return;
    }
    if (fstat(fd, &st) < 0) {
        close(fd);
        send_err(c, "cannot stat");
        return;
    }
    len = (long)st.st_size;
    buf = (char *)malloc((unsigned)(len > 0 ? len : 1));
    if (buf == 0) {
        close(fd);
        send_err(c, "out of memory");
        return;
    }
    got = 0;
    while (got < len) {
        int n;

        n = read(fd, buf + got, (int)(len - got));
        if (n <= 0)
            break;
        got += n;
    }
    close(fd);
    send_data(c, buf, got);
    free(buf);
}

static void do_put(int c, char *path, long len)
{
    int fd;
    char *buf;
    long got;

    fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) {
        send_err(c, "cannot create");
        return;
    }
    buf = (char *)malloc(65536);
    if (buf == 0) {
        close(fd);
        send_err(c, "out of memory");
        return;
    }
    got = 0;
    while (got < len) {
        int want, n;

        want = (int)(len - got);
        if (want > 65536)
            want = 65536;
        n = read(c, buf, want);
        if (n <= 0)
            break;
        if (write(fd, buf, n) != n) {
            close(fd);
            free(buf);
            send_err(c, "write failed");
            return;
        }
        got += n;
    }
    close(fd);
    free(buf);
    if (got != len) {
        send_err(c, "short read");
        return;
    }
    send_data(c, "", 0);
}

static void handle(int c)
{
    char line[4096];
    char ch;
    int n;
    long len;
    char *out;

    while (1) {
        n = 0;
        while (1) {
            int r;

            r = read(c, &ch, 1);
            if (r <= 0) {
                return;
            }
            if (ch == '\n')
                break;
            if (ch == '\r')
                continue;
            if (n < (int)sizeof(line) - 1)
                line[n++] = ch;
        }
        line[n] = 0;
        if (n == 0)
            continue;

        if (strncmp(line, "SH ", 3) == 0) {
            out = slurp_cmd(line + 3, &len);
            if (out == 0) {
                send_err(c, "popen failed");
                continue;
            }
            send_data(c, out, len);
            free(out);
        } else if (strncmp(line, "GET ", 4) == 0) {
            do_get(c, line + 4);
        } else if (strncmp(line, "PUT ", 4) == 0) {
            char *sp;

            sp = strchr(line + 4, ' ');
            if (sp == 0) {
                send_err(c, "bad PUT");
                continue;
            }
            *sp = 0;
            len = atol(sp + 1);
            do_put(c, line + 4, len);
        } else if (strcmp(line, "QUIT") == 0) {
            return;
        } else {
            send_err(c, "unknown command");
        }
    }
}

int main(int argc, char **argv)
{
    int port, srv, c, on;
    struct sockaddr_in sin;
    struct linger lg;

    port = 9999;
    if (argc > 1)
        port = atoi(argv[1]);

    srv = socket(AF_INET, SOCK_STREAM, 0);
    if (srv < 0) {
        perror("socket");
        exit(1);
    }
    on = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, (char *)&on, sizeof(on));
    memset((char *)&sin, 0, sizeof(sin));
    sin.sin_family = AF_INET;
    sin.sin_addr.s_addr = htonl(INADDR_ANY);
    sin.sin_port = htons((unsigned short)port);
    if (bind(srv, (struct sockaddr *)&sin, sizeof(sin)) < 0) {
        perror("bind");
        exit(1);
    }
    listen(srv, 5);

    while (1) {
        c = accept(srv, 0, 0);
        if (c < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        lg.l_onoff = 1;
        lg.l_linger = 5;
        setsockopt(c, SOL_SOCKET, SO_LINGER, (char *)&lg, sizeof(lg));
        handle(c);
        close(c);
    }
    close(srv);
    return 0;
}
