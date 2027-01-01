package kv;

import java.util.function.Consumer;

/** What both Java stores do. Keys and values are passed as ranges of byte arrays, as they arrive from the network. */
public interface Store {
    int MAX_KEY_BYTES = 250;

    /** Receives a value: its length first, then its bytes in one or more pieces. */
    interface Sink {
        void begin(int length);

        void append(byte[] source, int offset, int length);
    }

    /** Returns false, changing nothing, if the key is invalid or the entry could never fit. */
    boolean set(byte[] key, int keyOffset, int keyLength, byte[] value, int valueOffset, int valueLength);

    boolean get(byte[] key, int keyOffset, int keyLength, Sink sink);

    boolean del(byte[] key, int keyOffset, int keyLength);

    long entries();

    long dataBytes();

    long evictions();

    /** For tests: visits every key from least to most recently used. */
    void visitOldestFirst(Consumer<byte[]> visit);
}
