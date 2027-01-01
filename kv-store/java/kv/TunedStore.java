package kv;

import java.lang.invoke.MethodHandles;
import java.lang.invoke.VarHandle;
import java.nio.ByteOrder;
import java.util.Arrays;
import java.util.function.Consumer;

/**
 * The tuned Java version: everything lives in one byte array allocated at startup, so there is almost nothing
 * for the garbage collector to do. cpp/tuned_store.hpp uses the same layout and algorithms. Keep the two in step.
 *
 * <pre>
 * block:       [ index: one 4-byte slot number per cell ][ slots, all the same size ]
 *
 * first slot:  next slot | newer entry | older entry | hash | value length | key length | payload
 *              0           4             8             12     16             20           22
 * later slots: next slot | payload
 *              0           4
 * </pre>
 *
 * The key and then the value fill the payload bytes, running on into later slots if needed.
 * The slot size is set at startup. It works best when a typical entry just fits in one slot: smaller slots
 * split entries into pieces, and larger ones waste space. slotBytesFor() picks that size.
 * Slot numbers start at 1, so 0 means "none". The index uses open addressing with linear probing.
 */
public final class TunedStore implements Store {
    private static final int CACHE_LINE = 64; // slot sizes are a multiple of this
    private static final int NEXT = 0, NEWER = 4, OLDER = 8, HASH = 12, VALUE_LENGTH = 16, KEY_LENGTH = 20;
    private static final int FIRST_START = 22, NEXT_START = 4;
    private static final long MULTIPLIER = 0x9E3779B97F4A7C15L;
    private static final VarHandle INT =
            MethodHandles.byteArrayViewVarHandle(int[].class, ByteOrder.LITTLE_ENDIAN);
    private static final VarHandle LONG =
            MethodHandles.byteArrayViewVarHandle(long[].class, ByteOrder.LITTLE_ENDIAN);

    private final byte[] block;
    private final long budget;
    private final int slots, maxEntries, slotBytes, cells, slotsStart;
    private long dataBytes, evictions;
    private int entries, usedSlots;
    private int touchedSlots; // slots handed out at least once
    private int free, newest, oldest;

    /**
     * budget: the most key and value bytes to hold before evicting.
     * slots and maxEntries fix the size of the block. Running out of either also evicts.
     */
    public TunedStore(long budget, int slots, int maxEntries, int slotBytes) {
        if (slots <= 0 || maxEntries <= 0) throw new IllegalArgumentException("slots and maxEntries must be positive");
        if (slotBytes <= 0 || slotBytes % CACHE_LINE != 0)
            throw new IllegalArgumentException("slotBytes must be a multiple of 64");
        long cellCount = (long) maxEntries + maxEntries / 3 + 1;
        long start = (cellCount * 4 + CACHE_LINE - 1) / CACHE_LINE * CACHE_LINE;
        this.block = new byte[Math.toIntExact(start + (long) slots * slotBytes)];
        this.budget = budget;
        this.slots = slots;
        this.maxEntries = maxEntries;
        this.slotBytes = slotBytes;
        this.cells = (int) cellCount;
        this.slotsStart = (int) start;
    }

    @Override
    public boolean set(byte[] key, int keyOffset, int keyLength, byte[] value, int valueOffset, int valueLength) {
        long size = (long) keyLength + valueLength;
        if (keyLength == 0 || keyLength > MAX_KEY_BYTES || size > budget) return false;
        long needed = slotsFor(size, slotBytes);
        if (needed > slots) return false;

        int hash = hashOf(key, keyOffset, keyLength);
        int ref = find(key, keyOffset, keyLength, hash);
        if (ref != 0) {
            long oldSize = sizeOf(ref);
            if (slotsFor(oldSize, slotBytes) == needed) { // overwrite in place
                write(ref, key, keyOffset, keyLength, value, valueOffset, valueLength);
                dataBytes += size - oldSize;
                moveToFront(ref);
                while (dataBytes > budget) evictOldest();
                return true;
            }
            remove(ref);
        }
        while (dataBytes + size > budget || usedSlots + needed > slots || entries == maxEntries) evictOldest();

        ref = allocate((int) needed);
        putInt(ref, HASH, hash);
        write(ref, key, keyOffset, keyLength, value, valueOffset, valueLength);
        linkFront(ref);
        int cell = home(hash);
        while (cellAt(cell) != 0) cell = nextCell(cell);
        setCell(cell, ref);
        dataBytes += size;
        entries++;
        return true;
    }

    @Override
    public boolean get(byte[] key, int keyOffset, int keyLength, Sink sink) {
        int ref = find(key, keyOffset, keyLength, hashOf(key, keyOffset, keyLength));
        if (ref == 0) return false;
        moveToFront(ref);

        int left = getInt(ref, VALUE_LENGTH);
        sink.begin(left);
        int skip = keyLength, start = FIRST_START, room = slotBytes - FIRST_START;
        while (left > 0) {
            if (skip < room) {
                int n = Math.min(room - skip, left);
                sink.append(block, slot(ref) + start + skip, n);
                left -= n;
                skip = 0;
            } else {
                skip -= room;
            }
            ref = getInt(ref, NEXT);
            start = NEXT_START;
            room = slotBytes - NEXT_START;
        }
        return true;
    }

    @Override
    public boolean del(byte[] key, int keyOffset, int keyLength) {
        int ref = find(key, keyOffset, keyLength, hashOf(key, keyOffset, keyLength));
        if (ref == 0) return false;
        remove(ref);
        return true;
    }

    @Override
    public long entries() {
        return entries;
    }

    @Override
    public long dataBytes() {
        return dataBytes;
    }

    @Override
    public long evictions() {
        return evictions;
    }

    public long memoryBytes() {
        return block.length;
    }

    /** The smallest slot that holds an entry of this size (key plus value) whole. */
    public static int slotBytesFor(long size) {
        return Math.toIntExact((FIRST_START + size + CACHE_LINE - 1) / CACHE_LINE * CACHE_LINE);
    }

    public static long slotsFor(long size, int slotBytes) {
        int first = slotBytes - FIRST_START, next = slotBytes - NEXT_START;
        return size <= first ? 1 : 1 + (size - first + next - 1) / next;
    }

    /** Also throws if the links, index or slot counts disagree with each other. */
    @Override
    public void visitOldestFirst(Consumer<byte[]> visit) {
        long data = 0;
        int seen = 0, used = 0, filled = 0, unused = 0, older = 0;
        for (int ref = oldest; ref != 0; older = ref, ref = getInt(ref, NEWER)) {
            byte[] key = keyOf(ref);
            if (getInt(ref, OLDER) != older || find(key, 0, key.length, hashOf(key, 0, key.length)) != ref
                    || ++seen > entries) throw new IllegalStateException("links or index are broken");
            for (int s = ref; s != 0; s = getInt(s, NEXT)) used++;
            data += sizeOf(ref);
            visit.accept(key);
        }
        for (int cell = 0; cell < cells; cell++) if (cellAt(cell) != 0) filled++;
        for (int s = free; s != 0; s = getInt(s, NEXT)) unused++;
        if (older != newest || seen != entries || filled != entries || data != dataBytes || used != usedSlots
                || used + unused != touchedSlots) throw new IllegalStateException("counts are broken");
    }

    private int slot(int ref) {
        return slotsStart + (ref - 1) * slotBytes;
    }

    private int getInt(int ref, int field) {
        return (int) INT.get(block, slot(ref) + field);
    }

    private void putInt(int ref, int field, int value) {
        INT.set(block, slot(ref) + field, value);
    }

    private int cellAt(int cell) {
        return (int) INT.get(block, cell * 4);
    }

    private void setCell(int cell, int ref) {
        INT.set(block, cell * 4, ref);
    }

    private int nextCell(int cell) {
        return cell + 1 == cells ? 0 : cell + 1;
    }

    private int home(int hash) {
        return (int) (Integer.toUnsignedLong(hash) * cells >>> 32);
    }

    private int keyLength(int ref) {
        return block[slot(ref) + KEY_LENGTH] & 0xFF;
    }

    private long sizeOf(int ref) {
        return (long) keyLength(ref) + getInt(ref, VALUE_LENGTH);
    }

    /** Eight bytes at a time. */
    private static int hashOf(byte[] key, int offset, int length) {
        long h = length * MULTIPLIER;
        for (int left = length; left > 0; ) {
            long word = 0;
            int n = Math.min(left, 8);
            if (n == 8) word = (long) LONG.get(key, offset);
            else for (int i = 0; i < n; i++) word |= (key[offset + i] & 0xFFL) << (8 * i);
            h = (h ^ word) * MULTIPLIER;
            h ^= h >>> 32;
            offset += n;
            left -= n;
        }
        return (int) (h * MULTIPLIER >>> 32);
    }

    private int find(byte[] key, int offset, int length, int hash) {
        for (int cell = home(hash); ; cell = nextCell(cell)) {
            int ref = cellAt(cell);
            if (ref == 0) return 0;
            if (getInt(ref, HASH) == hash && keyMatches(ref, key, offset, length)) return ref;
        }
    }

    private boolean keyMatches(int ref, byte[] key, int offset, int length) {
        if (keyLength(ref) != length) return false;
        int start = FIRST_START, room = slotBytes - FIRST_START;
        for (int left = length; ; ) {
            int n = Math.min(room, left);
            int at = slot(ref) + start;
            if (!Arrays.equals(block, at, at + n, key, offset, offset + n)) return false;
            offset += n;
            left -= n;
            if (left == 0) return true;
            ref = getInt(ref, NEXT);
            start = NEXT_START;
            room = slotBytes - NEXT_START;
        }
    }

    private byte[] keyOf(int ref) {
        byte[] key = new byte[keyLength(ref)];
        int start = FIRST_START, room = slotBytes - FIRST_START;
        for (int done = 0; done < key.length; ) {
            int n = Math.min(room, key.length - done);
            System.arraycopy(block, slot(ref) + start, key, done, n);
            done += n;
            ref = getInt(ref, NEXT);
            start = NEXT_START;
            room = slotBytes - NEXT_START;
        }
        return key;
    }

    /** Fills a chain that already has the right number of slots. */
    private void write(int ref, byte[] key, int keyOffset, int keyLength, byte[] value, int valueOffset, int valueLength) {
        putInt(ref, VALUE_LENGTH, valueLength);
        block[slot(ref) + KEY_LENGTH] = (byte) keyLength;
        byte[] part = key;
        int offset = keyOffset, left = keyLength, at = FIRST_START;
        for (boolean onValue = false; ; ) {
            if (left == 0) {
                if (onValue) return;
                onValue = true;
                part = value;
                offset = valueOffset;
                left = valueLength;
                continue;
            }
            if (at == slotBytes) {
                ref = getInt(ref, NEXT);
                at = NEXT_START;
            }
            int n = Math.min(slotBytes - at, left);
            System.arraycopy(part, offset, block, slot(ref) + at, n);
            offset += n;
            left -= n;
            at += n;
        }
    }

    /** Returns a chain of slots. The caller has checked that enough are free. */
    private int allocate(int count) {
        int chain = 0;
        usedSlots += count;
        for (; count > 0; count--) {
            int ref = free;
            if (ref != 0) free = getInt(ref, NEXT);
            else ref = ++touchedSlots;
            putInt(ref, NEXT, chain);
            chain = ref;
        }
        return chain;
    }

    private void linkFront(int ref) {
        putInt(ref, NEWER, 0);
        putInt(ref, OLDER, newest);
        if (newest != 0) putInt(newest, NEWER, ref);
        else oldest = ref;
        newest = ref;
    }

    private void unlink(int ref) {
        int newer = getInt(ref, NEWER), older = getInt(ref, OLDER);
        if (newer != 0) putInt(newer, OLDER, older);
        else newest = older;
        if (older != 0) putInt(older, NEWER, newer);
        else oldest = newer;
    }

    private void moveToFront(int ref) {
        if (ref == newest) return;
        unlink(ref);
        linkFront(ref);
    }

    private void evictOldest() {
        remove(oldest);
        evictions++;
    }

    private void remove(int ref) {
        // Find its index cell, then shift later cells back so that no lookup meets a gap.
        int gap = home(getInt(ref, HASH));
        while (cellAt(gap) != ref) gap = nextCell(gap);
        for (int cell = nextCell(gap); cellAt(cell) != 0; cell = nextCell(cell)) {
            int start = home(getInt(cellAt(cell), HASH));
            if (distance(start, cell) >= distance(gap, cell)) {
                setCell(gap, cellAt(cell));
                gap = cell;
            }
        }
        setCell(gap, 0);

        unlink(ref);
        dataBytes -= sizeOf(ref);
        entries--;
        while (ref != 0) {
            int next = getInt(ref, NEXT);
            putInt(ref, NEXT, free);
            free = ref;
            usedSlots--;
            ref = next;
        }
    }

    private int distance(int from, int to) {
        return to >= from ? to - from : to + cells - from;
    }
}
