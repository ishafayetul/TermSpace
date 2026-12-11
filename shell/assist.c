/* Bash 5.2 loadable builtin. No terminal escape sequences or command evaluation. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <unistd.h>

/* The Bash 5.2 loadable-builtin ABI and the Readline entry points exported by Bash. */
typedef struct word_desc { char *word; int flags; } Word;
typedef struct word_list { struct word_list *next; Word *word; } Words;
struct builtin {
    char *name;
    int (*function)(Words *);
    int flags;
    const char *const *documentation;
    const char *usage;
    char *handle;
};
typedef struct { char *name, *value; char flags; } Alias;
typedef struct { char *name; } Variable;
typedef struct { char *line, *timestamp; void *data; } History;
extern struct builtin *shell_builtins;
extern int num_shell_builtins, last_command_exit_value, history_base, history_length;
extern int expand_aliases, current_command_line_count, running_trap, rl_editing_mode;
extern void *hashed_filenames;
extern void *hash_search(const char *, void *, int);
extern Alias **all_aliases(void);
extern Variable **all_shell_functions(void);
extern History *history_get(int);
extern char *get_string_value(const char *);
extern char *rl_line_buffer, *rl_prompt, *rl_display_prompt;
extern int rl_point, rl_end, rl_done;
extern unsigned long rl_readline_state;
extern int (*rl_pre_input_hook)(void), (*rl_event_hook)(void), (*rl_getc_function)(FILE *);
extern void (*rl_redisplay_function)(void), (*rl_deprep_term_function)(void);
extern int rl_insert_text(const char *), rl_delete_text(int, int);
extern int rl_begin_undo_group(void), rl_end_undo_group(void);

#define CHANNEL 197
#define LINE 4096
#define PACKET 32768
#define ENABLED 1
#define RL_READCMD 0x0000008UL
#define RL_TRANSIENT_MODES (0x0000010UL | 0x00007c0UL | 0x0007800UL | 0x0b00000UL)

static pid_t owner, peer;
static int channel = -1;
static unsigned long long sequence;
static bool primary, pending_prompt, use_history;
static int pending_status;
static int previous_point = -1;
static char previous_line[LINE + 1], submitted[LINE + 1];
static int (*original_input)(void), (*original_event)(void), (*original_getc)(FILE *);
static void (*original_deprep)(void);

static bool local(void)
{
    const char *term = get_string_value("TERM");
    return channel >= 0 && term && strcmp(term, "dumb") != 0 && getpid() == owner &&
        tcgetpgrp(STDIN_FILENO) == getpgrp() &&
        !get_string_value("SSH_CONNECTION") && !get_string_value("SSH_TTY") &&
        !get_string_value("SSH_CLIENT") && !get_string_value("TMUX") && !get_string_value("STY");
}

static bool safe_bytes(const char *value, size_t size)
{
    for (size_t i = 0; i < size; i++) {
        unsigned char c = value[i];
        if (c < 32 || c == 127 || strchr(";&|<>`$!(){}*?[]#", c))
            return false;
    }
    return true;
}

static void send_packet(const char *packet, size_t size)
{
    if (send(channel, packet, size, MSG_DONTWAIT | MSG_NOSIGNAL) < 0 &&
        (errno == EPIPE || errno == ECONNRESET || errno == ENOTCONN)) {
        close(channel);
        channel = -1;
    }
}

static size_t field(char *packet, size_t size, const char *value)
{
    size_t len = value ? strnlen(value, LINE + 1) : 0;
    if (len > LINE || size + len + 1 > PACKET)
        return size;
    if (len)
        memcpy(packet + size, value, len);
    packet[size + len] = '\0';
    return size + len + 1;
}

static size_t named_field(char *packet, size_t n, const char *name)
{
    if (name && strlen(name) <= 80 && strspn(name, "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.+-@") == strlen(name))
        return field(packet, n, name);
    return n;
}

static bool history_safe(const char *line)
{
    /* Only fixed read-only forms leave Bash's history. No arbitrary arguments or expansions. */
    static const char *const forms[] = {
        "ls", "ls -a", "ls -l", "ls -la", "ls --help", "pwd", "git status", "git diff",
        "git log", "git branch", "git remote -v", "docker ps", "docker ps -a", "docker images",
        "docker compose ps", "docker compose ls", "ros2 topic list", "ros2 node list",
        "ros2 service list", "colcon list", "pip list", "python3 --version", "kubectl version",
        "systemctl --failed", "apt list", NULL
    };
    for (size_t i = 0; forms[i]; i++)
        if (strcmp(forms[i], line) == 0)
            return true;
    return false;
}

static void prompt(int status)
{
    char packet[PACKET] = "P";
    char number[16];
    size_t n = 2;
    snprintf(number, sizeof number, "%d", status);
    n = field(packet, n, number);
    const char *path = get_string_value("PATH"), *home = get_string_value("HOME");
    bool has_path = path && strnlen(path, LINE + 1) <= LINE;
    n = field(packet, n, has_path ? "1" : "0");
    n = field(packet, n, has_path ? path : "");
    n = field(packet, n, home && strlen(home) <= LINE ? home : "");
    n = field(packet, n, status || (use_history && history_safe(submitted)) ? submitted : "");
    explicit_bzero(submitted, sizeof submitted);
    for (int i = 0; i < num_shell_builtins && n < 16384; i++)
        if (shell_builtins[i].flags & ENABLED)
            n = named_field(packet, n, shell_builtins[i].name);
    Alias **aliases = expand_aliases ? all_aliases() : NULL;
    for (size_t i = 0; aliases && aliases[i] && n < 16384; i++)
        n = named_field(packet, n, aliases[i]->name);
    free(aliases);
    Variable **functions = all_shell_functions();
    for (size_t i = 0; functions && functions[i] && n < 16384; i++)
        n = named_field(packet, n, functions[i]->name);
    free(functions);
    n = field(packet, n, "");
    for (int offset = 1; use_history && offset <= history_length && offset <= 128; offset++) {
        History *entry = history_get(history_base + history_length - offset);
        if (entry && history_safe(entry->line))
            n = field(packet, n, entry->line);
    }
    send_packet(packet, n);
}

static void snapshot(void)
{
    if (!primary || !local() || !rl_editing_mode || rl_done || rl_display_prompt != rl_prompt ||
        rl_readline_state & RL_TRANSIENT_MODES || rl_point < 0 || rl_point > rl_end ||
        rl_end < 0 || rl_end > LINE || current_command_line_count > 0 ||
        !safe_bytes(rl_line_buffer, (size_t)rl_end)) {
        if (previous_point != -1 && channel >= 0 && getpid() == owner) {
            previous_point = -1;
            explicit_bzero(previous_line, sizeof previous_line);
            send_packet("X", 1);
        }
        return;
    }
    if (previous_point == rl_point && strcmp(previous_line, rl_line_buffer) == 0)
        return;
    previous_point = rl_point;
    memcpy(previous_line, rl_line_buffer, (size_t)rl_end + 1);
    char packet[PACKET] = "E";
    size_t n = 2 + (size_t)snprintf(packet + 2, 40, "%llu", ++sequence) + 1;
    n += (size_t)snprintf(packet + n, 16, "%d", rl_point) + 1;
    size_t command_size = strcspn(previous_line, " ");
    char command[81];
    bool hashed = false;
    if (hashed_filenames && command_size && command_size < sizeof command) {
        memcpy(command, previous_line, command_size);
        command[command_size] = '\0';
        hashed = hash_search(command, hashed_filenames, 0) != NULL;
    }
    n = field(packet, n, hashed ? "1" : "0");
    n = field(packet, n, previous_line);
    send_packet(packet, n);
}

static int editing(void)
{
    int status = original_input ? original_input() : 0;
    primary = pending_prompt && local();
    pending_prompt = false;
    previous_point = -1;
    if (primary)
        prompt(pending_status);
    snapshot();
    return status;
}

static void deprep(void)
{
    if (primary && local() && rl_done && rl_end > 0 && rl_line_buffer[0] != ' '  && rl_end <= LINE &&
        safe_bytes(rl_line_buffer, (size_t)rl_end))
        memcpy(submitted, rl_line_buffer, (size_t)rl_end + 1);
    primary = false;
    previous_point = -1;
    explicit_bzero(previous_line, sizeof previous_line);
    if (channel >= 0 && getpid() == owner)
        send_packet("X", 1);
    original_deprep();
}

void termspace_assist_builtin_unload(char *name);

static void process_request(void)
{
    if (!primary || !local() || !rl_editing_mode || rl_done || !(rl_readline_state & RL_READCMD) ||
        rl_readline_state & RL_TRANSIENT_MODES || rl_display_prompt != rl_prompt)
        return;
    char packet[LINE + 64];
    union { struct cmsghdr align; char data[CMSG_SPACE(sizeof(struct ucred))]; } control;
    struct iovec vector = {packet, sizeof packet};
    struct msghdr message = {.msg_iov = &vector, .msg_iovlen = 1,
                            .msg_control = control.data, .msg_controllen = sizeof control.data};
    ssize_t len = recvmsg(channel, &message, MSG_DONTWAIT);
    if (len == 0) {
        termspace_assist_builtin_unload(NULL);
        return;
    }
    if (len < 0 || message.msg_flags & (MSG_TRUNC | MSG_CTRUNC))
        return;
    struct cmsghdr *header = CMSG_FIRSTHDR(&message);
    if (!header || header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_CREDENTIALS ||
        header->cmsg_len != CMSG_LEN(sizeof(struct ucred)))
        return;
    struct ucred credentials;
    memcpy(&credentials, CMSG_DATA(header), sizeof credentials);
    if (credentials.pid != peer || credentials.uid != getuid())
        return;
    if (len == 2 && packet[0] == 'H') {
        use_history = packet[1] == '1';
        return;
    }
    if (packet[len - 1] != '\0' || previous_point != rl_point || rl_point != rl_end || strcmp(previous_line, rl_line_buffer))
        return;
    char prefix[40];
    int size = snprintf(prefix, sizeof prefix, "%llu", sequence) + 1;
    if (len <= size || memcmp(prefix, packet, (size_t)size) != 0)
        return;
    const char *replacement = packet + size;
    size_t length = (size_t)len - (size_t)size - 1;
    if (!length || length > LINE || !safe_bytes(replacement, length))
        return;
    rl_begin_undo_group();
    rl_delete_text(0, rl_end);
    rl_point = 0;
    rl_insert_text(replacement);
    rl_end_undo_group();
    rl_redisplay_function();
    snapshot();
}

static int event(void)
{
    int status = original_event ? original_event() : 0;
    snapshot();
    process_request();
    return status;
}

static int keyboard(FILE *stream)
{
    /* Readline uses a different resize path when its redisplay function is replaced. */
    snapshot();
    process_request();
    return original_getc(stream);
}

static int assist(Words *args)
{
    int status = last_command_exit_value;
    if (!args)
        return 1;
    const char *operation = args->word->word;
    if (strcmp(operation, "init") == 0 && args->next && channel < 0) {
        char *end;
        long pid = strtol(args->next->word->word, &end, 10);
        int pass = 1, type;
        socklen_t size = sizeof type;
        if (*end || pid < 2 || pid != getppid() ||
            getsockopt(CHANNEL, SOL_SOCKET, SO_TYPE, &type, &size) < 0 || type != SOCK_SEQPACKET ||
            fcntl(CHANNEL, F_SETFD, FD_CLOEXEC) < 0 ||
            setsockopt(CHANNEL, SOL_SOCKET, SO_PASSCRED, &pass, sizeof pass) < 0 ||
            getrandom(&sequence, sizeof sequence, GRND_NONBLOCK) != sizeof sequence)
            return 1;
        sequence &= UINT64_MAX >> 1;
        channel = CHANNEL;
        owner = getpid();
        peer = (pid_t)pid;
        use_history = args->next->next && strcmp(args->next->next->word->word, "1") == 0;
        return 0;
    }
    if (strcmp(operation, "start") == 0 && local() && !original_deprep) {
        original_input = rl_pre_input_hook;
        original_event = rl_event_hook;
        original_getc = rl_getc_function;
        original_deprep = rl_deprep_term_function;
        if (!original_deprep || !original_getc)
            return 1;
        rl_pre_input_hook = editing;
        rl_event_hook = event;
        rl_getc_function = keyboard;
        rl_deprep_term_function = deprep;
        return 0;
    }
    if (strcmp(operation, "prompt") == 0 && original_deprep) {
        pending_prompt = local() && !running_trap;
        pending_status = status;
        return status;
    }
    return 1;
}

void termspace_assist_builtin_unload(char *name)
{
    (void)name;
    if (rl_pre_input_hook == editing) rl_pre_input_hook = original_input;
    if (rl_event_hook == event) rl_event_hook = original_event;
    if (rl_getc_function == keyboard) rl_getc_function = original_getc;
    if (rl_deprep_term_function == deprep) rl_deprep_term_function = original_deprep;
    if (channel >= 0) close(channel);
    channel = -1;
}

static const char *const help[] = {"Connect Readline to TermSpace's private assistance channel.", NULL};
struct builtin termspace_assist_struct = {"termspace_assist", assist, ENABLED, help,
                                         "termspace_assist init PID | start | prompt", NULL};
