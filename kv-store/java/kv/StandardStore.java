package kv;

import static java.nio.charset.StandardCharsets.ISO_8859_1;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.function.Consumer;

/** The ordinary Java version: a LinkedHashMap that keeps its entries in order of use. */
public final class StandardStore implements Store {
    private final LinkedHashMap<String, byte[]> entries = new LinkedHashMap<>(16, 0.75f, true);
    private final long budget;
    private long dataBytes;
    private long evictions;

    /** budget: the most key and value bytes to hold before evicting. */
    public StandardStore(long budget) {
        this.budget = budget;
    }

    @Override
    public boolean set(byte[] key, int keyOffset, int keyLength, byte[] value, int valueOffset, int valueLength) {
        if (keyLength == 0 || keyLength > MAX_KEY_BYTES || (long) keyLength + valueLength > budget) return false;
        byte[] copy = Arrays.copyOfRange(value, valueOffset, valueOffset + valueLength);
        byte[] old = entries.put(text(key, keyOffset, keyLength), copy);
        dataBytes += valueLength - (old == null ? -keyLength : old.length);
        while (dataBytes > budget) evictOldest();
        return true;
    }

    @Override
    public boolean get(byte[] key, int keyOffset, int keyLength, Sink sink) {
        byte[] value = entries.get(text(key, keyOffset, keyLength));
        if (value == null) return false;
        sink.begin(value.length);
        sink.append(value, 0, value.length);
        return true;
    }

    @Override
    public boolean del(byte[] key, int keyOffset, int keyLength) {
        byte[] old = entries.remove(text(key, keyOffset, keyLength));
        if (old == null) return false;
        dataBytes -= keyLength + old.length;
        return true;
    }

    @Override
    public long entries() {
        return entries.size();
    }

    @Override
    public long dataBytes() {
        return dataBytes;
    }

    @Override
    public long evictions() {
        return evictions;
    }

    @Override
    public void visitOldestFirst(Consumer<byte[]> visit) {
        entries.keySet().forEach(key -> visit.accept(key.getBytes(ISO_8859_1)));
    }

    private void evictOldest() {
        var oldest = entries.pollFirstEntry();
        dataBytes -= oldest.getKey().length() + oldest.getValue().length;
        evictions++;
    }

    /** ISO 8859-1 maps every byte to one character, so any key survives the trip and takes one byte per character. */
    private static String text(byte[] key, int offset, int length) {
        return new String(key, offset, length, ISO_8859_1);
    }
}
