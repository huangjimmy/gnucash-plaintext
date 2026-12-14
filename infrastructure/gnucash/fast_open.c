/*
 * Opening a book on GnuCash below 5.7 without searching an account's whole
 * split list for every split put in it (Q-061).
 *
 * Up to GnuCash 5.6 an account holds its splits in a GList, and
 * `gnc_account_insert_split` starts with
 *
 *     if (g_list_find (priv->splits, s)) return FALSE;
 *
 * While a book is read from a file, every split is new to its account, so that
 * search walks the whole list and finds nothing. An account holding 36,500
 * splits is searched 36,500 times, each time longer, and opening the book
 * takes time in the square of the account's splits: 16.7 s on GnuCash 5.5 for
 * a book of 36,500 transactions opened read-only, 2.5 s with this library.
 * GnuCash 5.7 keeps
 * the splits in a vector beside a hash table and asks the table instead.
 *
 * This library defines `g_list_find`. Loaded into the process before GnuCash
 * with RTLD_GLOBAL, it comes before GLib in the order the dynamic linker
 * searches, so GnuCash's engine calls this definition instead of GLib's.
 *
 * It answers every call the way GLib does, by walking the list, except one
 * kind. It keeps the set of splits that are in some account's list: a split
 * is added when `gnc_account_insert_split` is about to put it in a list, and
 * taken out when `gnc_account_remove_split` finds it in one. Asked by
 * `gnc_account_insert_split` about a split that is not in that set, the split
 * is in no account's list, so it is not in this one, and the answer is NULL
 * without walking anything. A split in the set is searched for as GLib would.
 *
 * So an answer is never different from GLib's, only sometimes quicker. That
 * holds as long as every split reaches an account's list through
 * `gnc_account_insert_split`, which is the only place `Account.cpp` adds one up
 * to 5.6, and as long as the caller is known for certain. The caller is read
 * from the return address with `dladdr1`, and is taken to be one of the two
 * functions only when the address lies inside that function's own symbol. Where
 * it cannot be read, as on a libc without `dladdr1`, every call walks the list.
 *
 * On GnuCash 5.7 and later neither function calls `g_list_find`, so nothing is
 * answered from the set and every call walks the list, as GLib's does. Calls
 * from inside libglib stay there, because GLib binds them to itself; calls from
 * GObject, GIO, GTK, WebKit and every other library come here, and walk.
 *
 * Two things keep it from changing an answer or stopping a process:
 *
 * - The caller is looked up with no lock of this library's held. `dladdr1`
 *   takes the dynamic linker's lock, and `dlopen` holds that lock while it
 *   runs a library's constructors, which may call `g_list_find`. Looked up
 *   under this library's lock, the two threads each waited for the lock the
 *   other held, measured with a constructor that sleeps inside `dlopen`.
 * - A split the set could not record, for want of memory, is in an account's
 *   list and not in the set. From then on every insert-search walks the list.
 *
 * Setting GNUCASH_PLAINTEXT_FAST_OPEN=off keeps the library from being loaded
 * at all (`load_the_fast_open_library` in `infrastructure/gnucash/engine.py`).
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <link.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* GLib's list node, as `glib/glist.h` declares it. */
typedef struct _GList GList;
struct _GList {
    void *data;
    GList *next;
    GList *prev;
};

enum caller { NOT_KNOWN_YET = 0, ANOTHER_FUNCTION = 1, INSERTING_A_SPLIT = 2, REMOVING_A_SPLIT = 3 };

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

/*
 * Two open-addressed hash tables of pointers, each slot holding a key or one
 * of the two markers. A pointer to code or to a split is never 0 or 1.
 */
#define EMPTY ((uintptr_t)0)
#define REMOVED ((uintptr_t)1)

struct table {
    uintptr_t *keys;
    unsigned char *values;
    size_t capacity;   /* a power of two, or 0 */
    size_t used;       /* keys and REMOVED markers */
};

/* Return address -> which function made the call. */
static struct table callers;
/* Every split that is in some account's list. */
static struct table splits_in_a_list;
/* How many searches were answered without walking a list. */
static unsigned long answered_without_walking;
/* Set once a split could not be recorded: every insert-search walks from then on. */
static int the_set_is_incomplete;

/*
 * How many searches this library has answered without walking a list, since
 * the process began. Opening a book on GnuCash below 5.7 adds about one for
 * every split; on 5.7 and later it stays at 0. Read by the tests, through
 * `searches_answered_without_walking` in `infrastructure/gnucash/engine.py`.
 */
unsigned long gnucash_plaintext_fast_open_answers(void)
{
    pthread_mutex_lock(&lock);
    unsigned long answers = answered_without_walking;
    pthread_mutex_unlock(&lock);
    return answers;
}

/*
 * Mixed in 64 bits whatever the width of a pointer: on a 32-bit processor a
 * shift of 33 bits on a `uintptr_t` is undefined.
 */
static size_t slot_of(uintptr_t key, size_t capacity)
{
    uint64_t mixed = (uint64_t)key;
    mixed ^= mixed >> 33;
    mixed *= 0xff51afd7ed558ccdULL;
    mixed ^= mixed >> 33;
    return (size_t)mixed & (capacity - 1);
}

/* The slot holding `key`, or (size_t)-1. */
static size_t find(const struct table *t, uintptr_t key)
{
    if (t->capacity == 0)
        return (size_t)-1;
    size_t at = slot_of(key, t->capacity);
    while (t->keys[at] != EMPTY) {
        if (t->keys[at] == key)
            return at;
        at = (at + 1) & (t->capacity - 1);
    }
    return (size_t)-1;
}

/*
 * Make room for one more key. Returns 0 where memory could not be had.
 *
 * The table is rebuilt at four times the keys it holds, not at twice its size:
 * a process that opens many books puts many splits in and takes them out
 * again, and the slots they leave marked REMOVED are dropped by the rebuild.
 */
static int make_room(struct table *t)
{
    if ((t->used + 1) * 2 <= t->capacity)
        return 1;
    size_t live = 0;
    for (size_t i = 0; i < t->capacity; i++)
        if (t->keys[i] != EMPTY && t->keys[i] != REMOVED)
            live++;
    size_t capacity = 1024;
    while (capacity < (live + 1) * 4)
        capacity *= 2;
    uintptr_t *keys = calloc(capacity, sizeof *keys);
    unsigned char *values = calloc(capacity, sizeof *values);
    if (keys == NULL || values == NULL) {
        free(keys);
        free(values);
        return 0;
    }
    size_t used = 0;
    for (size_t i = 0; i < t->capacity; i++) {
        if (t->keys[i] == EMPTY || t->keys[i] == REMOVED)
            continue;
        size_t at = slot_of(t->keys[i], capacity);
        while (keys[at] != EMPTY)
            at = (at + 1) & (capacity - 1);
        keys[at] = t->keys[i];
        values[at] = t->values[i];
        used++;
    }
    free(t->keys);
    free(t->values);
    t->keys = keys;
    t->values = values;
    t->capacity = capacity;
    t->used = used;
    return 1;
}

/* Add `key`. Returns 0 where memory could not be had. */
static int add(struct table *t, uintptr_t key, unsigned char value)
{
    if (!make_room(t))
        return 0;
    size_t at = slot_of(key, t->capacity);
    while (t->keys[at] != EMPTY && t->keys[at] != REMOVED)
        at = (at + 1) & (t->capacity - 1);
    if (t->keys[at] == EMPTY)
        t->used++;
    t->keys[at] = key;
    t->values[at] = value;
    return 1;
}

static int is_inside(const void *address, const char *name, const Dl_info *info,
                     const ElfW(Sym) *symbol)
{
    return info->dli_sname != NULL && symbol != NULL
        && strcmp(info->dli_sname, name) == 0
        && (uintptr_t)address >= (uintptr_t)info->dli_saddr
        && (uintptr_t)address < (uintptr_t)info->dli_saddr + symbol->st_size;
}

static enum caller read_the_caller(const void *address)
{
#ifdef __GLIBC__
    Dl_info info;
    const ElfW(Sym) *symbol = NULL;
    if (dladdr1(address, &info, (void **)&symbol, RTLD_DL_SYMENT) == 0)
        return ANOTHER_FUNCTION;
    if (is_inside(address, "gnc_account_insert_split", &info, symbol))
        return INSERTING_A_SPLIT;
    if (is_inside(address, "gnc_account_remove_split", &info, symbol))
        return REMOVING_A_SPLIT;
#else
    (void)address;
    (void)is_inside;
#endif
    return ANOTHER_FUNCTION;
}

/*
 * Which function made the call from `address`. Read from `callers` where it is
 * there. Otherwise looked up with `dladdr1` while this library holds no lock,
 * because `dladdr1` takes the dynamic linker's lock (see the top of this file),
 * and then kept.
 */
static enum caller caller_at(const void *address)
{
    pthread_mutex_lock(&lock);
    size_t at = find(&callers, (uintptr_t)address);
    enum caller caller = at != (size_t)-1 ? (enum caller)callers.values[at] : NOT_KNOWN_YET;
    pthread_mutex_unlock(&lock);
    if (caller != NOT_KNOWN_YET)
        return caller;
    caller = read_the_caller(address);
    pthread_mutex_lock(&lock);
    /* Another thread may have kept it meanwhile. Where memory ran out it is
     * not kept, and is looked up again next time. */
    if (find(&callers, (uintptr_t)address) == (size_t)-1)
        add(&callers, (uintptr_t)address, (unsigned char)caller);
    pthread_mutex_unlock(&lock);
    return caller;
}

/* GLib's search: the first node holding `data`, or NULL. */
static GList *walk(GList *list, const void *data)
{
    while (list != NULL && list->data != data)
        list = list->next;
    return list;
}

GList *g_list_find(GList *list, const void *data)
{
    const void *address = __builtin_return_address(0);
    enum caller caller = caller_at(address);
    if (caller == INSERTING_A_SPLIT) {
        pthread_mutex_lock(&lock);
        if (!the_set_is_incomplete
                && find(&splits_in_a_list, (uintptr_t)data) == (size_t)-1) {
            if (add(&splits_in_a_list, (uintptr_t)data, 1)) {
                /* In no account's list, so not in this one. GnuCash puts it in now. */
                answered_without_walking++;
                pthread_mutex_unlock(&lock);
                return NULL;
            }
            /* Memory ran out: GnuCash puts this split in a list the set does
             * not know of, so the set can no longer say a split is in none. */
            the_set_is_incomplete = 1;
        }
        pthread_mutex_unlock(&lock);
    }
    GList *found = walk(list, data);
    if (caller == REMOVING_A_SPLIT && found != NULL) {
        /* GnuCash takes it out of the list now. */
        pthread_mutex_lock(&lock);
        size_t at = find(&splits_in_a_list, (uintptr_t)data);
        if (at != (size_t)-1)
            splits_in_a_list.keys[at] = REMOVED;
        pthread_mutex_unlock(&lock);
    }
    return found;
}
