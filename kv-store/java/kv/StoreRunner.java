package kv;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.util.HexFormat;

/**
 * Test helper: reads store commands on stdin and prints each result.
 * Keys and values are in hex, with "-" for empty. See tests/run.py.
 */
public final class StoreRunner {
    private static final class Collect implements Store.Sink {
        int length;
        final ByteArrayOutputStream value = new ByteArrayOutputStream();

        @Override
        public void begin(int n) {
            length = n;
        }

        @Override
        public void append(byte[] source, int offset, int n) {
            value.write(source, offset, n);
        }
    }

    public static void main(String[] args) throws IOException {
        Store store = switch (args[0]) {
            case "standard" -> new StandardStore(Long.parseLong(args[1]));
            case "tuned" -> new TunedStore(
                    Long.parseLong(args[1]), Integer.parseInt(args[2]), Integer.parseInt(args[3]),
                    Integer.parseInt(args[4]));
            default -> throw new IllegalArgumentException("store must be standard or tuned");
        };
        var in = new BufferedReader(new InputStreamReader(System.in));
        var out = new StringBuilder();
        for (String line; (line = in.readLine()) != null; ) {
            String[] words = line.split(" ");
            // Offsets of 1 check that the stores respect the range they are given.
            byte[] key = words.length > 1 ? padded(words[1]) : null;
            switch (words[0]) {
                case "SET" -> {
                    byte[] value = padded(words[2]);
                    out.append(store.set(key, 1, key.length - 2, value, 1, value.length - 2) ? "OK" : "REJECTED");
                }
                case "GET" -> {
                    var found = new Collect();
                    if (!store.get(key, 1, key.length - 2, found)) out.append("NOT_FOUND");
                    else if (found.length != found.value.size()) out.append("WRONG_LENGTH");
                    else out.append("VALUE ").append(toHex(found.value.toByteArray()));
                }
                case "DEL" -> out.append(store.del(key, 1, key.length - 2) ? "OK" : "NOT_FOUND");
                case "STATS" -> out.append(store.entries()).append(' ').append(store.dataBytes())
                        .append(' ').append(store.evictions());
                case "KEYS" -> {
                    out.append("KEYS");
                    store.visitOldestFirst(k -> out.append(' ').append(toHex(k)));
                }
                default -> throw new IllegalArgumentException("unknown command " + words[0]);
            }
            out.append('\n');
        }
        System.out.print(out);
    }

    private static byte[] padded(String hex) {
        return HexFormat.of().parseHex("ff" + (hex.equals("-") ? "" : hex) + "ff");
    }

    private static String toHex(byte[] bytes) {
        return bytes.length == 0 ? "-" : HexFormat.of().formatHex(bytes);
    }
}
