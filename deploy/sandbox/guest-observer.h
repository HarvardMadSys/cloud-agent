#ifndef FREEINFERENCE_GUEST_OBSERVER_H
#define FREEINFERENCE_GUEST_OBSERVER_H

#include <linux/types.h>

#define FI_OBSERVER_VERSION 2
#define FI_TASK_COMM_LEN 16
#define FI_EXECUTABLE_LEN 192

enum fi_process_event_kind {
    FI_PROCESS_FORK = 1,
    FI_PROCESS_EXEC = 2,
    /* sched_process_exit: exit_code, the group's peak RSS and the task's I/O
     * bytes are final. group_dead says whether this exit emptied the group. */
    FI_PROCESS_EXIT = 3,
    /* sched_switch in TASK_DEAD: only now is the scheduler's runtime final. The
     * tick-based utime/stime at exit is zero for most sub-millisecond
     * processes. */
    FI_PROCESS_DONE = 4,
};

/* Exit-time counters this kernel exposed. A clear bit is unavailable, not zero. */
enum fi_process_counter {
    FI_COUNTER_CPU = 1U << 0,    /* cpu_ns: se.sum_exec_runtime at TASK_DEAD */
    FI_COUNTER_MAXRSS = 1U << 1, /* maxrss_pages: the thread group's peak RSS */
    FI_COUNTER_IO = 1U << 2,     /* read_bytes / write_bytes: storage I/O */
    FI_COUNTER_XACCT = 1U << 3,  /* rchar / wchar: bytes through read/write */
    FI_COUNTER_GROUP = 1U << 4,  /* group_dead is known (signal->live read) */
};

/* What one census cycle could read. A clear bit is unavailable, never zero. */
enum fi_window_counter {
    FI_WINDOW_CPU = 1U << 0,          /* cpu_ns, the scheduler's own total */
    FI_WINDOW_STORAGE_IO = 1U << 1,   /* read_bytes / write_bytes per task */
    FI_WINDOW_PSS = 1U << 2,          /* pss_bytes is a real member sum */
    FI_WINDOW_PSS_COMPLETE = 1U << 3, /* every member address space was read */
    /* Address spaces were summed once each, by thread group. */
    FI_WINDOW_ADDRESS_SPACES_DEDUPED = 1U << 4,
    FI_WINDOW_TRUNCATED = 1U << 5, /* the census hit its task bound */
    /* Every live task yielded its scheduler runtime, or there was none. Clear
     * means the CPU total is a floor. Says nothing about task I/O
     * (FI_WINDOW_STORAGE_IO). */
    FI_WINDOW_READING_COMPLETE = 1U << 6,
};

/* Fixed-width ring-buffer ABI shared by the BPF program and trusted loader. */
struct fi_process_event {
    __u64 mono_ns;
    /* Per task: the host folds a group's threads into its leader. maxrss is
     * settled by the last thread to leave, and is in pages. */
    __u64 cpu_ns;
    __u64 maxrss_pages;
    __u64 read_bytes;
    __u64 write_bytes;
    __u64 rchar;
    __u64 wchar;
    __u32 uid;
    __u32 pid;
    __u32 tgid;
    __u32 ppid;
    __s32 exit_code;
    __u8 kind;
    __u8 counters;
    /* This exit brought the group's live thread count to zero. A leader whose
     * threads live on reports 0, and the last thread reports 1. */
    __u8 group_dead;
    __u8 reserved;
    char comm[FI_TASK_COMM_LEN];
    char filename[FI_EXECUTABLE_LEN];
};

/* One live task's counters. cpu_ns is the scheduler's own runtime, the quantity
 * the exit records carry. starttime_ticks is field 22 of /proc/<tid>/stat; with
 * the boot identifier and the TID it is the instance key, so a recycled PID
 * inherits no baseline. */
struct fi_thread_sample {
    __u64 cpu_ns;
    __u64 read_bytes;
    __u64 write_bytes;
    __u64 starttime_ticks;
    __u64 pss_bytes;
    __u32 uid;
    __u32 tid;
    __u32 tgid;
    __u8 counters;
    __u8 reserved[3];
};

#define FI_WINDOW_MEASUREMENT_ID_BYTES 64
#define FI_WINDOW_MAX_OPEN 16
#define FI_WINDOW_SOCKET "/run/freeinference-observer/member-window.sock"
#define FI_WINDOW_DRIVER "/usr/local/libexec/freeinference-member-window"
#define FI_WINDOW_REQUEST_VERSION 1U

/* One census cycle. A non-zero `error` still carries what the cycle read.
 * `sample_seq` echoes the requester's counter, so the host sees a missing
 * cycle. */
struct fi_window_sample {
    __u64 mono_ns;
    __u64 sample_seq;
    __u64 tasks;
    __u64 address_spaces;
    __u64 pss_bytes;
    __u64 pss_failed;
    __u32 uid;
    __u32 error;
    char measurement_id[FI_WINDOW_MEASUREMENT_ID_BYTES];
};

/* The fixed request the trusted driver sends over FI_WINDOW_SOCKET. */
enum fi_window_request_kind {
    /* Bind a member UID to a measurement and take its baseline census, before
     * the prompt is sent. */
    FI_WINDOW_REGISTER = 1,
    /* Take one more census of an open window. */
    FI_WINDOW_SAMPLE = 2,
    /* Stop tracking the window. The caller takes the final census first. */
    FI_WINDOW_CLOSE = 3,
    /* Report which live counters this guest can read; takes no window. */
    FI_WINDOW_PROBE = 4,
};

/* Success means the records reached the journal, not that every counter was
 * available. */
enum fi_window_status {
    FI_WINDOW_OK = 0,
    FI_WINDOW_ERR_REQUEST = 1,
    FI_WINDOW_ERR_UNKNOWN = 2,
    FI_WINDOW_ERR_BUSY = 3,
    FI_WINDOW_ERR_LIMIT = 4,
    FI_WINDOW_ERR_IDENTITY = 5,
    FI_WINDOW_ERR_JOURNAL = 6,
    /* The census ran but could not read every address space it found. */
    FI_WINDOW_ERR_INCOMPLETE = 7,
};

struct fi_window_request {
    __u32 version;
    __u32 kind;
    __u32 uid;
    /* The requester's cycle counter, echoed into the record. */
    __u32 sample_seq;
    char measurement_id[FI_WINDOW_MEASUREMENT_ID_BYTES];
};

#endif
