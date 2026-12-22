# What a review looks for

Read this before you review a change, and before you write a test. Each point is a reason to send the change back.

## Waiting

- **No fixed sleep.** Nothing waits "long enough" for something to be ready. Wait for the thing itself: join the thread, wait for the process, take the lock, wait on the event or the condition, read until the pipe ends.
- **Where there is no event to wait for** (a file that another program writes, a port that opens), a loop may look for it. It sleeps 1 second at most between looks, checks the condition itself and not a sign of it, and has a deadline.
- **Every wait has a limit**: joins, locks, queues, processes, pipes, HTTP. When it runs out, the error says what did not come, and what was started is stopped, with its children.
- **Who waits also notices a death.** If the thread or process that should answer fails, is killed or exits, the one waiting gets the error at once, not at the limit.

## Threads and processes

- **`multiprocessing` needs a reason, and has no place in a test.** For heavy numbers the Rust core on threads comes first, behind a call that returns or raises. Where processes are right, use `concurrent.futures.ProcessPoolExecutor` with a limit on each wait: a `multiprocessing.Pool` loses the work of a process that exits, and waits for it for ever.
- **Work is split over threads in one place**, the function in the core that is made for it. It returns the first error, stops the rest, and turns a panic into an error. No second one.
- **Code that runs in a thread never exits the program.** It raises an ordinary error; only the command itself calls `sys.exit`.
- A lock is held for a few lines, never over a read, a process or a call to code that takes another lock.

## Tests

- **A test moves a fake clock; it never waits for real time.** Python: a clock passed in, or one put in the place of `monotonic`, as `Clock` in `tests/test_sender.py`. Swift: a clock passed in. To check that something happens after 3 seconds, move the clock 3 seconds. Keep the product's real intervals. If a test can't move the time in the code, change the code first.
- **One function, a few numbers.** The test makes its small input itself, calls the function, and looks at what comes back. A file, a process, a thread or a whole walk in a test needs a reason, in a comment.
- **Checking that bad input is refused** is a call of the function that checks, with the bad value.
- **Threads are tested in the function that splits the work**, and nowhere else: a job that fails, one that panics, one that is stopped.
- **The whole program runs once** in all the tests, on a tiny walk, to show that its parts fit together.
- **Time**: a test over 1 second needs a reason, 20 seconds is the limit that ends it, and all of them take less than a minute.
- **Would it fail?** Take the line out that the test is about, or turn its condition round. If the test still passes, it checks nothing.

## Claims about speed

- They come with the seconds on the clock, the seconds of processor and what the rest was spent waiting for, for each step, and these add up.
- The same walk gives the same result before and after, or the change says what differs and why.
