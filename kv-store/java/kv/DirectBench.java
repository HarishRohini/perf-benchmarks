package kv;

import com.sun.management.OperatingSystemMXBean;
import java.lang.management.ManagementFactory;
import java.lang.management.MemoryType;
import java.util.Arrays;

/**
 * Times each store operation by calling the store directly, with no network.
 * cpp/direct_bench.cpp does exactly the same work, and describes each step. Keep the two in step.
 */
public final class DirectBench {
    private static final int KEY_BYTES = 16, VALUE_OFFSETS = 4096, BATCHES = 10;
    private static final String[] STEPS = {"get_found", "get_missing", "set_replace", "set_evict", "del", "set_new"};

    /** splitmix64 */
    private static final class Random {
        private long state;

        Random(long seed) {
            state = seed;
        }

        long next() {
            long z = (state += 0x9E3779B97F4A7C15L);
            z = (z ^ (z >>> 30)) * 0xBF58476D1CE4E5B9L;
            z = (z ^ (z >>> 27)) * 0x94D049BB133111EBL;
            return z ^ (z >>> 31);
        }
    }

    /** Copies the value out, as a server would into its reply. */
    private static final class Reply implements Store.Sink {
        private final byte[] buffer;
        private int at;
        long check;

        Reply(int size) {
            buffer = new byte[size];
        }

        @Override
        public void begin(int length) {
            at = 0;
        }

        @Override
        public void append(byte[] source, int offset, int length) {
            System.arraycopy(source, offset, buffer, at, length);
            at += length;
            check += buffer[at - 1] & 0xFF;
        }
    }

    private Store store;
    private final int n, valueBytes;
    private final byte[] insert, read, missing, replace, other, remove, values;
    private final Reply reply;

    private DirectBench(Store store, int n, int valueBytes) {
        this.store = store;
        this.n = n;
        this.valueBytes = valueBytes;
        insert = shuffledKeys(0, n, 1);
        read = shuffledKeys(0, n, 2);
        missing = shuffledKeys(n, n, 3);
        replace = shuffledKeys(0, n, 4);
        other = shuffledKeys(n, n, 5);
        remove = shuffledKeys(n, n, 6);
        values = new byte[VALUE_OFFSETS + valueBytes];
        var random = new Random(7);
        for (int i = 0; i < values.length; i++) values[i] = (byte) random.next();
        reply = new Reply(valueBytes + 1);
    }

    /** Keys first..first+n-1 in random order, packed together as the bytes of a request would be. */
    private static byte[] shuffledKeys(int first, int n, long seed) {
        int[] order = new int[n];
        for (int i = 0; i < n; i++) order[i] = first + i;
        var random = new Random(seed);
        for (int i = n - 1; i > 0; i--) {
            int j = (int) Long.remainderUnsigned(random.next(), i + 1);
            int swap = order[i];
            order[i] = order[j];
            order[j] = swap;
        }
        byte[] keys = new byte[n * KEY_BYTES];
        Arrays.fill(keys, (byte) '0');
        for (int i = 0; i < n; i++) {
            int key = i * KEY_BYTES;
            keys[key] = 'k';
            keys[key + 1] = 'e';
            keys[key + 2] = 'y';
            keys[key + 3] = ':';
            for (int digit = key + KEY_BYTES - 1, number = order[i]; number > 0; digit--, number /= 10)
                keys[digit] = (byte) ('0' + number % 10);
        }
        return keys;
    }

    private int setAll(byte[] keys, int from, int to) {
        int done = 0;
        for (int i = from; i < to; i++)
            if (store.set(keys, i * KEY_BYTES, KEY_BYTES, values, i % VALUE_OFFSETS, valueBytes)) done++;
        return done;
    }

    private int getAll(byte[] keys) {
        int done = 0;
        for (int i = 0; i < n; i++) if (store.get(keys, i * KEY_BYTES, KEY_BYTES, reply)) done++;
        return done;
    }

    private int delAll(byte[] keys, int from, int to) {
        int done = 0;
        for (int i = from; i < to; i++) if (store.del(keys, i * KEY_BYTES, KEY_BYTES)) done++;
        return done;
    }

    private void fill() {
        require(setAll(insert, 0, n) == n && store.entries() == n, "fill");
    }

    private void round(long[] spent) {
        long evicted = store.evictions();
        long t0 = System.nanoTime();
        int found = getAll(read);
        long t1 = System.nanoTime();
        int absent = getAll(missing);
        long t2 = System.nanoTime();
        int replaced = setAll(replace, 0, n);
        long t3 = System.nanoTime();
        int added = setAll(other, 0, n);
        long t4 = System.nanoTime();
        spent[0] += t1 - t0;
        spent[1] += t2 - t1;
        spent[2] += t3 - t2;
        spent[3] += t4 - t3;
        int deleted = 0, inserted = 0;
        for (int batch = 0; batch < BATCHES; batch++) {
            int from = (int) ((long) n * batch / BATCHES), to = (int) ((long) n * (batch + 1) / BATCHES);
            long start = System.nanoTime();
            deleted += delAll(remove, from, to);
            long middle = System.nanoTime();
            inserted += setAll(insert, from, to);
            spent[4] += middle - start;
            spent[5] += System.nanoTime() - middle;
        }
        require(found == n && absent == 0 && replaced == n && added == n && deleted == n && inserted == n,
                "operation count");
        require(store.evictions() - evicted == n && store.entries() == n, "evictions");
    }

    private void time(double warmSeconds, double seconds) {
        long[] spent = new long[STEPS.length];
        fill();
        long warmEnd = System.nanoTime() + (long) (warmSeconds * 1e9);
        for (int i = 0; i < 2 || System.nanoTime() < warmEnd; i++) round(spent);
        Arrays.fill(spent, 0);
        // Process CPU time includes the garbage collector's and compiler's threads.
        var system = (OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        long cpu = system.getProcessCpuTime(), wall = System.nanoTime();
        int rounds = 0;
        while (rounds < 3 || System.nanoTime() - wall < seconds * 1e9) {
            round(spent);
            rounds++;
        }
        double ops = (double) rounds * n, allWall = System.nanoTime() - wall, allCpu = system.getProcessCpuTime() - cpu;
        for (int i = 0; i < STEPS.length; i++) System.out.printf("%s %.2f%n", STEPS[i], spent[i] / ops);
        System.out.printf("all %.2f%ncpu %.2f%n", allWall / ops / STEPS.length, allCpu / ops / STEPS.length);
    }

    /** Lets the runner confirm that both languages use the same keys and values. */
    private long inputCheck() {
        long h = 0;
        for (byte[] bytes : new byte[][] {insert, read, missing, replace, other, remove, values})
            for (byte b : bytes) h = h * 31 + (b & 0xFF);
        return h;
    }

    private static void require(boolean ok, String what) {
        if (!ok) throw new IllegalStateException("wrong result: " + what);
    }

    /** What was left on the heap by a collection, as recorded at the time, so that nothing allocated since counts. */
    private static long liveBytes() {
        for (int i = 0; i < 2; i++) System.gc();
        long live = 0;
        for (var pool : ManagementFactory.getMemoryPoolMXBeans())
            if (pool.getType() == MemoryType.HEAP) live += pool.getCollectionUsage().getUsed();
        return live;
    }

    private static Store create(String kind, int n, int valueBytes) {
        long entry = KEY_BYTES + valueBytes;
        return kind.equals("standard")
                ? new StandardStore(n * entry)
                : new TunedStore(n * entry, Math.toIntExact(n * TunedStore.slotsFor(entry)), n);
    }

    /** DirectBench <time|memory> <standard|tuned> <entries> <value bytes> [warm-up seconds] [seconds] */
    public static void main(String[] args) {
        int n = Integer.parseInt(args[2]), valueBytes = Integer.parseInt(args[3]);
        if (args[0].equals("memory")) {
            var bench = new DirectBench(create(args[1], n, valueBytes), n, valueBytes);
            bench.fill();
            liveBytes(); // the first reading loads classes that would otherwise be counted
            long with = liveBytes();
            bench.store = null;
            System.out.printf("bytes_per_entry %.1f%n", (double) (with - liveBytes()) / n);
        } else {
            var bench = new DirectBench(create(args[1], n, valueBytes), n, valueBytes);
            System.out.printf("input %016x%n", bench.inputCheck());
            bench.time(args.length > 4 ? Double.parseDouble(args[4]) : 1.5,
                    args.length > 5 ? Double.parseDouble(args[5]) : 1.5);
        }
    }
}
