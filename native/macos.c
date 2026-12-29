// Native bindings for the Mac service declared in src/macos.blood.
#include <CoreServices/CoreServices.h>
#include <dispatch/dispatch.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/mount.h>
#include <unistd.h>

// Negative action queries the current state. Never follow a replaced symlink.
int tmi_backup(const char *path, int action) {
    struct stat st;
    char resolved[PATH_MAX];
    if (lstat(path, &st) || !realpath(path, resolved)) return -1;
    if (action >= 0 && (S_ISLNK(st.st_mode) || strcmp(path, resolved))) return -2;
    CFURLRef url = CFURLCreateFromFileSystemRepresentation(NULL,
        (const UInt8 *)path, strlen(path), S_ISDIR(st.st_mode));
    if (!url) return -3;
    int result = action < 0 ? CSBackupIsItemExcluded(url, NULL)
                            : CSBackupSetItemExcluded(url, action != 0, false);
    CFRelease(url);
    return result;
}

// Process lifetime lock, not inherited by Git.
int tmi_lock(const char *name) {
    int fd = open(name, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    return fd < 0 ? -1 : flock(fd, LOCK_EX | LOCK_NB);
}

static FSEventStreamRef stream;
static dispatch_semaphore_t changed;
static CFMutableArrayRef roots;
static CFMutableArrayRef ignored;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static CFMutableSetRef pending;
static bool overflow;

static void notify(ConstFSEventStreamRef s, void *ctx, size_t n, void *paths,
                   const FSEventStreamEventFlags flags[], const FSEventStreamEventId ids[]) {
    pthread_mutex_lock(&mutex);
    bool empty = !overflow && !CFSetGetCount(pending);
    for (size_t i = 0; i < n && !overflow; i++) {
        if ((flags[i] & kFSEventStreamEventFlagMustScanSubDirs) || CFSetGetCount(pending) >= 512) {
            overflow = true;
            break;
        }
        CFSetAddValue(pending, CFArrayGetValueAtIndex((CFArrayRef)paths, i));
    }
    if (empty) dispatch_semaphore_signal(changed);
    pthread_mutex_unlock(&mutex);
}

void tmi_watch_path(const char *path, int skip) {
    CFMutableArrayRef *list = skip ? &ignored : &roots;
    if (!*list) *list = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
    CFStringRef str = CFStringCreateWithCString(NULL, path, kCFStringEncodingUTF8);
    if (str) {
        CFArrayAppendValue(*list, str);
        CFRelease(str);
    }
}

uint64_t tmi_cursor(void) { return FSEventsGetCurrentEventId(); }

// Query the cached mount table, without blocking on unreachable servers.
int64_t tmi_remote_mounts(char *out, size_t capacity) {
    struct statfs *mounts;
    int count = getmntinfo(&mounts, MNT_NOWAIT);
    if (count <= 0) return -1;
    size_t used = 0;
    for (int i = 0; i < count; i++) {
        if (mounts[i].f_flags & MNT_LOCAL) continue;
        const char *name = mounts[i].f_mntonname;
        size_t len = strlen(name) + 1;
        if (len > capacity - used) return -1;
        memcpy(out + used, name, len);
        used += len;
    }
    return (int64_t)used;
}

int64_t tmi_boot(void) {
    struct timeval boot;
    size_t len = sizeof(boot);
    if (sysctlbyname("kern.boottime", &boot, &len, NULL, 0)) return 0;
    return boot.tv_sec;
}

struct replay {
    dispatch_semaphore_t done;
    char *out;
    size_t used, capacity;
    bool failed;
};

static void history(ConstFSEventStreamRef stream, void *ctx, size_t n, void *paths,
                    const FSEventStreamEventFlags flags[], const FSEventStreamEventId ids[]) {
    struct replay *r = ctx;
    for (size_t i = 0; i < n; i++) {
        if (flags[i] & kFSEventStreamEventFlagHistoryDone) {
            dispatch_semaphore_signal(r->done);
            continue;
        }
        if (flags[i] & (kFSEventStreamEventFlagMustScanSubDirs |
                        kFSEventStreamEventFlagEventIdsWrapped |
                        kFSEventStreamEventFlagRootChanged |
                        kFSEventStreamEventFlagMount | kFSEventStreamEventFlagUnmount)) {
            r->failed = true;
        }
        if (r->failed) continue;
        const char *p = ((char **)paths)[i];
        size_t len = strlen(p) + 1;
        if (len + 1 > r->capacity - r->used) {
            r->failed = true;
            continue;
        }
        // Historical records may only describe a directory. Do not assume
        // that an untyped event is a file and miss a new subtree.
        r->out[r->used++] = (flags[i] & kFSEventStreamEventFlagItemIsFile) &&
            !(flags[i] & kFSEventStreamEventFlagItemIsDir) ? 'F' : 'D';
        memcpy(r->out + r->used, p, len);
        r->used += len;
    }
}

static void barrier(void *ctx) {}

// One-shot replay. All callbacks finish before returning the borrowed buffer.
int64_t tmi_replay(uint64_t since, char *out, size_t capacity) {
    struct replay r = {dispatch_semaphore_create(0), out, 0, capacity, false};
    FSEventStreamContext context = {0, &r, NULL, NULL, NULL};
    dispatch_queue_t q = dispatch_queue_create("tmignore.replay", DISPATCH_QUEUE_SERIAL);
    FSEventStreamRef s = FSEventStreamCreate(NULL, history, &context, roots, since, 0,
        kFSEventStreamCreateFlagFileEvents | kFSEventStreamCreateFlagWatchRoot);
    CFRelease(roots);
    roots = NULL;
    if (s && ignored) FSEventStreamSetExclusionPaths(s, ignored);
    if (ignored) CFRelease(ignored);
    ignored = NULL;
    bool complete = false;
    if (s) {
        FSEventStreamSetDispatchQueue(s, q);
        if (FSEventStreamStart(s)) {
            complete = !dispatch_semaphore_wait(r.done, dispatch_time(DISPATCH_TIME_NOW, 2*NSEC_PER_SEC));
            if (complete) FSEventStreamFlushSync(s);
            FSEventStreamStop(s);
        }
        FSEventStreamInvalidate(s);
        dispatch_sync_f(q, NULL, barrier);
        FSEventStreamRelease(s);
    }
    dispatch_release(q);
    dispatch_release(r.done);
    return complete && !r.failed ? (int64_t)r.used : -1;
}

int tmi_start(double delay) {
    if (!changed) {
        changed = dispatch_semaphore_create(0);
        pending = CFSetCreateMutable(NULL, 0, &kCFTypeSetCallBacks);
    }
    if (stream) {
        FSEventStreamStop(stream);
        FSEventStreamInvalidate(stream);
        FSEventStreamRelease(stream);
    }
    stream = FSEventStreamCreate(NULL, notify, NULL, roots, kFSEventStreamEventIdSinceNow,
                                 delay, kFSEventStreamCreateFlagIgnoreSelf | kFSEventStreamCreateFlagUseCFTypes);
    CFRelease(roots);
    roots = NULL;
    if (!stream) return 0;
    if (ignored) {
        FSEventStreamSetExclusionPaths(stream, ignored);
        CFRelease(ignored);
        ignored = NULL;
    }
    FSEventStreamSetDispatchQueue(stream, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
    return FSEventStreamStart(stream);
}

// Each event names a changed directory. A dropped event or a buffer overflow
// requests a full scan (zero bytes) rather than returning a partial batch.
size_t tmi_wait(char *out, size_t capacity) {
    dispatch_semaphore_wait(changed, DISPATCH_TIME_FOREVER);
    pthread_mutex_lock(&mutex);
    const void *dirs[512];
    CFSetGetValues(pending, dirs);
    size_t used = 0;
    for (CFIndex i = 0; !overflow && i < CFSetGetCount(pending); i++) {
        if (used >= capacity || !CFStringGetCString(dirs[i], out + used, capacity - used, kCFStringEncodingUTF8)) {
            overflow = true;
            break;
        }
        used += strlen(out + used) + 1;
    }
    if (overflow) used = 0;
    overflow = false;
    CFSetRemoveAllValues(pending);
    pthread_mutex_unlock(&mutex);
    return used;
}
