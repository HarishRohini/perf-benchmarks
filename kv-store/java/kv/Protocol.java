package kv;

import static java.nio.charset.StandardCharsets.US_ASCII;

import java.util.Arrays;

/**
 * Turns request bytes into store calls and replies. cpp/protocol.hpp follows the same rules.
 * The protocol is described in PLAN.md.
 */
final class Protocol {
    static final int MAX_LINE_BYTES = 512, MAX_VALUE_BYTES = 1 << 20;

    enum Outcome {
        /** One request served; {@link #bytes} were used. */
        DONE,
        /** The request is incomplete; {@link #bytes} is the smallest size worth trying again with. */
        NEED_MORE,
        /** The end of the request cannot be found, so the connection must close after the reply. */
        BROKEN
    }

    /** A growing buffer of replies. Unsent replies are data[start..end). */
    static final class Replies implements Store.Sink {
        byte[] data = new byte[1024];
        int start, end;

        int size() {
            return end - start;
        }

        void clear() {
            start = end = 0;
        }

        void add(byte[] text) {
            append(text, 0, text.length);
        }

        void addNumber(long n) {
            int digits = 1;
            for (long rest = n / 10; rest > 0; rest /= 10) digits++;
            reserve(digits);
            for (int at = end + digits - 1; at >= end; at--, n /= 10) data[at] = (byte) ('0' + n % 10);
            end += digits;
        }

        @Override
        public void begin(int length) {
            add(VALUE);
            addNumber(length);
            add(LINE_BREAK);
        }

        @Override
        public void append(byte[] source, int offset, int length) {
            reserve(length);
            System.arraycopy(source, offset, data, end, length);
            end += length;
        }

        private void reserve(int more) {
            if (data.length - end < more) data = Arrays.copyOf(data, Math.max(data.length * 2, end + more));
        }
    }

    private static final byte[] GET = ascii("GET"), DEL = ascii("DEL"), SET = ascii("SET"), STATS = ascii("STATS");
    private static final byte[] OK = ascii("OK\n"), NOT_FOUND = ascii("NOT_FOUND\n"), VALUE = ascii("VALUE ");
    private static final byte[] LINE_BREAK = ascii("\n");
    private static final byte[] ENTRIES = ascii("STATS entries="), DATA = ascii(" data_bytes="), EVICTIONS = ascii(" evictions=");
    private static final byte[] LONG_LINE = ascii("ERROR line too long\n");
    private static final byte[] BAD_COUNT = ascii("ERROR wrong number of arguments\n");
    private static final byte[] BAD_KEY = ascii("ERROR key must be 1 to 250 bytes\n");
    private static final byte[] BAD_LENGTH = ascii("ERROR bad length\n");
    private static final byte[] LONG_VALUE = ascii("ERROR value too long\n");
    private static final byte[] BAD_END = ascii("ERROR value must end with a line break\n");
    private static final byte[] TOO_BIG = ascii("ERROR entry too big for this store\n");
    private static final byte[] UNKNOWN = ascii("ERROR unknown command\n");

    private final Store store;

    /** Goes with the last outcome. */
    int bytes;

    Protocol(Store store) {
        this.store = store;
    }

    /** Serves the first request in in[start..end), adding the reply to out. */
    Outcome serveOne(byte[] in, int start, int end, Replies out) {
        int lineBreak = find(in, start, Math.min(end, start + MAX_LINE_BYTES), '\n');
        if (lineBreak < 0) {
            if (end - start < MAX_LINE_BYTES) return result(Outcome.NEED_MORE, end - start + 1);
            return broken(out, LONG_LINE);
        }
        int used = lineBreak + 1 - start;
        int lineEnd = lineBreak > start && in[lineBreak - 1] == '\r' ? lineBreak - 1 : lineBreak;

        int space = find(in, start, lineEnd, ' ');
        int commandEnd = space < 0 ? lineEnd : space;
        int from = space + 1, length = lineEnd - from; // the arguments, if there is a space

        boolean get = matches(in, start, commandEnd, GET);
        if (get || matches(in, start, commandEnd, DEL)) {
            if (space < 0 || find(in, from, lineEnd, ' ') >= 0) out.add(BAD_COUNT);
            else if (length == 0 || length > Store.MAX_KEY_BYTES) out.add(BAD_KEY);
            else if (!get) out.add(store.del(in, from, length) ? OK : NOT_FOUND);
            else out.add(store.get(in, from, length, out) ? LINE_BREAK : NOT_FOUND);
            return result(Outcome.DONE, used);
        }

        if (matches(in, start, commandEnd, SET)) {
            int split = space < 0 ? -1 : find(in, from, lineEnd, ' ');
            if (split < 0) return broken(out, BAD_COUNT);
            if (split + 1 == lineEnd) return broken(out, BAD_LENGTH);
            int valueLength = 0;
            for (int i = split + 1; i < lineEnd; i++) {
                if (in[i] < '0' || in[i] > '9') return broken(out, BAD_LENGTH);
                valueLength = Math.min(valueLength * 10 + in[i] - '0', MAX_VALUE_BYTES + 1);
            }
            if (valueLength > MAX_VALUE_BYTES) return broken(out, LONG_VALUE);
            int total = used + valueLength + 1;
            if (end - start < total) return result(Outcome.NEED_MORE, total);
            if (in[start + total - 1] != '\n') return broken(out, BAD_END);
            int keyLength = split - from;
            if (keyLength == 0 || keyLength > Store.MAX_KEY_BYTES) out.add(BAD_KEY);
            else out.add(store.set(in, from, keyLength, in, start + used, valueLength) ? OK : TOO_BIG);
            return result(Outcome.DONE, total);
        }

        if (space < 0 && matches(in, start, commandEnd, STATS)) {
            out.add(ENTRIES);
            out.addNumber(store.entries());
            out.add(DATA);
            out.addNumber(store.dataBytes());
            out.add(EVICTIONS);
            out.addNumber(store.evictions());
            out.add(LINE_BREAK);
        } else {
            out.add(UNKNOWN);
        }
        return result(Outcome.DONE, used);
    }

    private Outcome result(Outcome outcome, int count) {
        bytes = count;
        return outcome;
    }

    private Outcome broken(Replies out, byte[] message) {
        out.add(message);
        return result(Outcome.BROKEN, 0);
    }

    private static int find(byte[] in, int from, int to, char wanted) {
        for (int i = from; i < to; i++) if (in[i] == wanted) return i;
        return -1;
    }

    private static boolean matches(byte[] in, int from, int to, byte[] word) {
        return Arrays.equals(in, from, to, word, 0, word.length);
    }

    private static byte[] ascii(String text) {
        return text.getBytes(US_ASCII);
    }
}
