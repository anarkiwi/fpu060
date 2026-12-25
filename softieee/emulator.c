// The parts of the FPU emulator that are rare or need no speed: decoding of
// addresses, control instructions, register lists, exceptions and contexts.

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

typedef struct {
  u32 word[3];
} fpreg;

typedef struct {
  u32 unused[8];
  u32 kind;       // frame type for fsave
  u32 operand[2]; // spare
  u8 in_use, unused_too[3];
  u32 fpcr, fpsr, fpiar;
  fpreg fp[8];
} context;

typedef struct {
  u32 r[16]; // d0-d7, a0-a7, with the address to continue at last on return
  u16 sr;
  u32 next;
  u16 format;
  u32 address, fault;
} __attribute__((packed, aligned(2))) state;

typedef struct node {
  struct node *next, *previous;
  u8 type, priority;
  const char *name;
} __attribute__((packed, aligned(2))) node;

typedef struct {
  node *head, *tail, *tail_previous;
} __attribute__((packed, aligned(2))) list;

typedef struct {
  node link;
  u16 entries;
  union {
    context *address;
    u32 requirements;
  };
  u32 length;
} __attribute__((packed, aligned(2))) memory_list;

enum {
  A7 = 15,
  GAP = 112,
  SUPERVISOR = 0x2000,
  TRACE = 0x8000,
  TRACE_BRANCH = 0x4000
};
enum { ILLEGAL = 4, TRAPCC = 7, PRIVILEGE = 8, TRACED = 9, LINE_F = 11 };
enum { FORMAT_ERROR = 14, BRANCH_UNORDERED = 48, UNIMPLEMENTED_EA = 60 };
enum { NULL_FRAME = 0, IDLE_FRAME = 0x6000, EXCEPTION_FRAME = 0xe000 };
enum { USER_CONTROL = 0xfff0, USER_STATUS = 0x0ffffff8, NAN_CODE = 0x01000000 };
enum { BSUN = 0x8000, ACCRUED_IOP = 0x80, KEEP_RESULT = 0x6400 };
enum { PUBLIC_CLEAR = 0x10001, NO_MEMORY = 0x00010000 };

enum { ALLOC_ENTRY = -222, CLOSE_LIBRARY = -414, OPEN_LIBRARY = -552 };
enum { SUPERVISOR_CALL = -30, ALERT = -108, CACHE_CLEAR_U = -636 };
enum { PUT_STR = -948, HAS_68881 = 0x10, HAS_68882 = 0x20 };
enum { OLDEST_DOS = 37, HAS_68060 = 0x80, HAS_FPU = 0x70, FAILED = 20 };

extern const char trap_return[], trampoline[], replace_vectors[];
extern const u16 truth[16];
int execute(state *, context *);

#ifdef ROUND_INTEGERS
#define VARIANT ", rounds integers"
#else
#define VARIANT ""
#endif

const char version[] = "$VER: FastFPU 1.0 (25.12.2026) amirebound" VARIANT;
const char context_name[] = "FPU context";
u8 *sysbase;
u32 previous_line_f, previous_unimplemented_ea;
static context shared;

#define THIS_TASK (*(u8 **)(sysbase + 276))
#define TASK_MEMORY(task) ((list *)((task) + 74))

#define INLINE static inline __attribute__((always_inline))

// GCC treats a6 as a frame pointer and drops stores through a variable in it.
#define CALL "exg %[base],%%a6\n\tjsr %c[offset](%%a6)\n\texg %[base],%%a6"

INLINE u32 call(u8 *library, int offset, u32 d0, u32 d1, const void *a0,
                const void *a1) {
  register u32 r0 asm("d0") = d0;
  register int r1 asm("d1") = d1;
  register const void *r8 asm("a0") = a0, *r9 asm("a1") = a1;
  asm volatile(CALL
               : "+d"(r0), "+d"(r1), "+a"(r8), "+a"(r9)
               : [base] "a"(library), [offset] "i"(offset)
               : "cc", "memory");
  return r0;
}

static void reset(context *c) {
  c->fpcr = c->fpsr = c->fpiar = 0;
  c->in_use = 0;
  c->kind = IDLE_FRAME;
  for (int i = 0; i < 8; i++)
    c->fp[i] = (fpreg){{0x7fff0000, ~0u, ~0u}};
}

// Exec frees the memory list, and with it the context, when the task ends.
void create_context(void) {
  static const memory_list request = {
      .entries = 1, .requirements = PUBLIC_CLEAR, .length = sizeof(context)};
  u32 result = call(sysbase, ALLOC_ENTRY, 0, 0, &request, 0);
  if ((int)result < 0) {
    register u32 code asm("d7") = NO_MEMORY;
    asm volatile(CALL
                 : "+d"(code)
                 : [base] "a"(sysbase), [offset] "i"(ALERT)
                 : "d0", "d1", "a0", "a1", "cc", "memory");
    return;
  }
  memory_list *m = (memory_list *)result;
  reset(m->address);
  m->link.name = context_name;
  list *l = TASK_MEMORY(THIS_TASK);
  if (!l->head) {
    l->head = (node *)&l->tail;
    l->tail = 0;
    l->tail_previous = (node *)l;
  }
  m->link.next = l->head;
  m->link.previous = (node *)l;
  l->head->previous = &m->link;
  l->head = &m->link;
}

static context *find_context(void) {
  u8 *task = THIS_TASK;
  if (task && TASK_MEMORY(task)->head)
    for (node *n = TASK_MEMORY(task)->head; n->next; n = n->next)
      if (n->name == context_name)
        return ((memory_list *)n)->address;
  return 0;
}

// Move the state below the stack of the program and leave through a vector.
static void *leave(state *s, u32 stack, int longs, const void *target) {
  if (!(s->sr & SUPERVISOR))
    asm volatile("move.l %0,%%usp" : : "a"(s->r[A7]));
  else
    stack = s->r[A7];
  s->r[A7] = (u32)target;
  u32 *from = (u32 *)s + 16 + longs, *to = (u32 *)stack;
  for (int i = 16 + longs; i--;)
    *--to = *--from;
  return to;
}

static const void *vector(int number) {
  u8 *base;
  asm volatile("movec %%vbr,%0" : "=r"(base));
  return *(const void **)(base + 4 * number);
}

static void *raise(state *s, u32 stack, int number, u32 pc) {
  s->next = pc;
  s->format = 4 * number;
  return leave(s, stack, 2, vector(number));
}

// The frame of exceptions that report an address besides the next instruction.
static void *raise_after(state *s, u32 stack, int format, int number,
                         u32 address) {
  s->format = format << 12 | 4 * number;
  s->address = address;
  return leave(s, stack, 3, vector(number));
}

static u32 fetch(const u16 **pc) {
  u32 value = (*pc)[0] << 16 | (*pc)[1];
  *pc += 2;
  return value;
}

static u32 displacement(const u16 **pc, int size) {
  return size == 3 ? fetch(pc) : size == 2 ? (u32)(short)*(*pc)++ : 0;
}

static u32 indexed(state *s, const u16 **pc, u32 base) {
  u32 word = *(*pc)++;
  u32 index = s->r[word >> 12];
  if (!(word & 0x800))
    index = (short)index;
  index <<= word >> 9 & 3;
  if (!(word & 0x100))
    return base + index + (signed char)word;
  if (word & 0x80)
    base = 0;
  if (word & 0x40)
    index = 0;
  base += displacement(pc, word >> 4 & 3);
  if (!(word & 7))
    return base + index;
  if (word & 4)
    return *(u32 *)base + index + displacement(pc, word & 3);
  return *(u32 *)(base + index) + displacement(pc, word & 3);
}

// Return zero for modes that have no memory address.
static u32 address_of(state *s, const u16 **pc, int ea, int size) {
  u32 *a = &s->r[8 + (ea & 7)], here = (u32)*pc;
  if (size == 1 && (ea & 7) == 7)
    size = 2;
  switch (ea >> 3) {
  case 2:
    return *a;
  case 3:
    *a += size;
    return *a - size;
  case 4:
    return *a -= size;
  case 5:
    return *a + displacement(pc, 2);
  case 6:
    return indexed(s, pc, *a);
  case 7:
    switch (ea & 7) {
    case 0:
      return displacement(pc, 2);
    case 1:
      return fetch(pc);
    case 2:
      return here + displacement(pc, 2);
    case 3:
      return indexed(s, pc, here);
    case 4:
      *pc += (size + 1) / 2;
      return here;
    }
  }
  return 0;
}

static int holds(context *c, int predicate) {
  if (predicate & 0x10 && c->fpsr & NAN_CODE)
    c->fpsr |= BSUN | ACCRUED_IOP;
  return truth[predicate & 15] >> (c->fpsr >> 24 & 15) & 1;
}

static int unordered_trap(context *c, int predicate) {
  return predicate & 0x10 && c->fpsr & NAN_CODE && c->fpcr & BSUN;
}

static void move_registers(context *c, u32 word, u32 mask, u32 *memory,
                           int down) {
  for (int i = 0; i < 8; i++, mask <<= 1)
    if (mask & 0x80) {
      fpreg *f = &c->fp[word & 0x1000 ? i : 7 - i];
      if (down)
        memory -= 3;
      for (int j = 0; j < 3; j++)
        if (word & 0x2000)
          memory[j] = f->word[j];
        else
          f->word[j] = memory[j];
      if (!down)
        memory += 3;
    }
}

static void move_controls(context *c, u32 word, u32 *memory) {
  static const u32 writable[] = {USER_CONTROL, USER_STATUS, ~0u};
  if (!(word & 0x1c00))
    word |= 0x400;
  for (int i = 0; i < 3; i++)
    if (word & 0x1000 >> i) {
      if (word & 0x2000)
        *memory++ = (&c->fpcr)[i];
      else
        (&c->fpcr)[i] = *memory++ & writable[i];
    }
}

static int bits(u32 mask) {
  int n = 0;
  for (; mask; mask &= mask - 1)
    n++;
  return n;
}

// Control registers and register lists; return zero if invalid.
static int move_multiple(state *s, context *c, const u16 **pc, int ea,
                         u32 word) {
  u32 *memory;
  c->in_use = 1;
  if (!(word & 0x4000)) {
    if (ea < 16) {
      memory = &s->r[ea];
    } else {
      int count = bits(word & 0x1c00);
      memory = (u32 *)address_of(s, pc, ea, 4 * (count ? count : 1));
    }
    if (memory)
      move_controls(c, word, memory);
    return memory != 0;
  }
  u32 mask = word & 0x800 ? s->r[word >> 4 & 7] : word;
  int down = ea >> 3 == 4, size = 12 * bits(mask & 0xff);
  memory = (u32 *)address_of(s, pc, ea, size);
  if (!memory || ea == 0x3c)
    return 0;
  move_registers(c, word, mask, down ? memory + size / 4 : memory, down);
  return 1;
}

static int conditional(state *s, context *c, const u16 **pc, int ea,
                       int predicate) {
  int met = holds(c, predicate);
  if (ea >> 3 == 1) {
    const u16 *base = *pc;
    u32 distance = displacement(pc, 2);
    u16 *counter = (u16 *)&s->r[ea & 7] + 1;
    if (!met && (*counter)-- != 0)
      *pc = (const u16 *)((u32)base + distance);
  } else if (ea < 8) {
    ((u8 *)&s->r[ea])[3] = -met;
  } else {
    u8 *memory = (u8 *)address_of(s, pc, ea, 1);
    if (!memory || ea > 0x39)
      return 0;
    *memory = -met;
  }
  return 1;
}

static const u8 SIZES[] = {4, 4, 12, 12, 2, 8, 1, 12};

// Fill in the frame fields that only a disabled FPU reports.
static void complete_frame(state *s, const u16 *pc, u32 word) {
  int ea = pc[-1] & 0x3f;
  s->fault = (u32)(pc++ - 1);
  if (word & 0x4000 && (word & 0xfc00) != 0x5c00 && ea >= 0x28)
    s->address = address_of(s, &pc, ea, SIZES[word >> 10 & 7]);
  s->next = (u32)pc;
}

static int exception_vector(u32 raised) {
  static const u8 vectors[] = {54, 52, 53, 51, 50, 49, 49};
  int i = 0;
  while (!(raised & 0x4000 >> i))
    i++;
  return vectors[i];
}

void *emulate(state *s) {
  int disabled = s->format >> 12 == 4, longs = disabled ? 4 : 2;
  u32 stack = (u32)&s->sr + GAP + 4 * longs;
  u32 fault = disabled ? s->fault : s->next;
  const u16 *pc = (const u16 *)fault;
  u32 opcode = *pc++, class = opcode >> 6 & 7, word = *pc, ea = opcode & 0x3f;
  int user = !(s->sr & SUPERVISOR), branched = 0, valid = 1;
  const void *old = (const void *)((s->format & 0xfff) == 4 * LINE_F
                                       ? previous_line_f
                                       : previous_unimplemented_ea);
  if (user)
    asm volatile("move.l %%usp,%0" : "=a"(s->r[A7]));
  else
    s->r[A7] = stack;
  if (opcode >> 9 != 0x79 || class > 5)
    return leave(s, stack, longs, old);
  context *c = find_context();
  if (!c) {
    if (user) {
      s->r[A7] -= 4;
      *(u32 *)s->r[A7] = fault;
      s->next = (u32)trampoline;
      s->format = 4 * LINE_F;
      return leave(s, stack, 2, trap_return);
    }
    c = &shared;
  }
  int predicate = class == 1 ? word & 0x3f : class < 4 ? opcode & 0x3f : 0;
  if (class && class < 4) {
    if (predicate > 0x1f)
      return raise(s, stack, ILLEGAL, fault);
    if (unordered_trap(c, predicate)) {
      holds(c, predicate);
      return raise(s, stack, BRANCH_UNORDERED, fault);
    }
  }
  switch (class) {
  case 0:
    if (word & 0x8000) {
      pc++;
      valid = move_multiple(s, c, &pc, ea, word);
      break;
    }
    if (!disabled)
      complete_frame(s, pc, word);
    pc = (const u16 *)s->next;
    fpreg *target = &c->fp[word >> 7 & 7], before = *target;
    valid = !execute(s, c);
    u32 raised = c->fpcr & c->fpsr & 0x7f00;
    if (!valid || !raised)
      break;
    c->kind = EXCEPTION_FRAME | (exception_vector(raised) - 48);
    if ((word & 0xe000) == 0x6000)
      return raise_after(s, stack, 3, exception_vector(raised),
                         ea < 16 ? 0 : s->address);
    if (raised & KEEP_RESULT)
      *target = before;
    return raise(s, stack, exception_vector(raised), (u32)pc);
  case 1:
    pc++;
    if (ea >= 0x3a) {
      pc += ea == 0x3a ? 1 : ea == 0x3b ? 2 : 0;
      if (ea > 0x3c)
        valid = 0;
      else if (holds(c, predicate)) {
        s->next = (u32)pc;
        return raise_after(s, stack, 2, TRAPCC, fault);
      }
    } else {
      valid = conditional(s, c, &pc, ea, predicate);
      branched = ea >> 3 == 1;
    }
    break;
  case 2:
  case 3: {
    u32 base = (u32)pc, distance = displacement(&pc, class);
    if (holds(c, predicate)) {
      pc = (const u16 *)(base + distance);
      branched = 1;
    }
    break;
  }
  default: {
    if (user)
      return raise(s, stack, PRIVILEGE, fault);
    u32 *memory = (u32 *)address_of(s, &pc, ea, 12);
    if (!memory) {
      valid = 0;
    } else if (class == 4) {
      memory[0] = c->in_use ? c->kind : NULL_FRAME;
      memory[1] = memory[2] = 0;
      c->kind = IDLE_FRAME;
    } else {
      u32 kind = memory[0] & 0xff00;
      if (kind != NULL_FRAME && kind != IDLE_FRAME && kind != EXCEPTION_FRAME)
        return raise(s, stack, FORMAT_ERROR, fault);
      if (kind == NULL_FRAME)
        reset(c);
      else
        c->in_use = 1;
    }
  }
  }
  if (!valid) {
    s->next = fault;
    s->format = 4 * LINE_F;
    return leave(s, stack, 2, old);
  }
  s->next = (u32)pc;
  if (s->sr & TRACE || (s->sr & TRACE_BRANCH && branched))
    return raise_after(s, stack, 2, TRACED, fault);
  s->format = 4 * LINE_F;
  return leave(s, stack, 2, trap_return);
}

static void print(const char *text) {
  u8 *dos = (u8 *)call(sysbase, OPEN_LIBRARY, OLDEST_DOS, 0, 0, "dos.library");
  if (!dos)
    return;
  call(dos, PUT_STR, 0, (u32)text, 0, 0);
  call(sysbase, CLOSE_LIBRARY, 0, 0, 0, dos);
}

// Stay in memory by detaching the program from the shell that loaded it.
static int detach(void) {
  u32 cli = *(u32 *)(THIS_TASK + 172) << 2;
  if (cli)
    *(u32 *)(cli + 60) = 0;
  return cli != 0;
}

int install(const char *arguments, u8 *exec) {
  static const char hidden[] = "HIDDEN";
  int i = 0;
  sysbase = exec;
  u16 *flags = (u16 *)(sysbase + 296);
  if (!(*flags & HAS_68060) || *flags & HAS_FPU) {
    print("FastFPU needs a 68LC060 without another FPU emulator\n");
    return FAILED;
  }
  if (!detach())
    return FAILED;
  while (hidden[i] && (arguments[i] & 0xdf) == hidden[i])
    i++;
  reset(&shared);
  register const void *function asm("a5") = replace_vectors;
  call(sysbase, CACHE_CLEAR_U, 0, 0, 0, 0);
  asm volatile(CALL
               : "+a"(function)
               : [base] "a"(sysbase), [offset] "i"(SUPERVISOR_CALL)
               : "d0", "d1", "a0", "a1", "cc", "memory");
  if (hidden[i])
    *flags |= HAS_68881 | HAS_68882;
  return 0;
}
