package kv;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.StandardSocketOptions;
import java.nio.ByteBuffer;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;

/**
 * The Java server: one thread, one Selector event loop. cpp/server.cpp works the same way.
 *
 * <pre>
 * Server &lt;port&gt; standard &lt;budget&gt;
 * Server &lt;port&gt; tuned &lt;budget&gt; &lt;slots&gt; &lt;max entries&gt; &lt;slot bytes&gt;
 * </pre>
 *
 * Port 0 picks a free port. Prints "ready &lt;port&gt;" once it is accepting connections.
 */
public final class Server {
    private static final int INPUT_BYTES = 16 << 10; // starting size of a connection's input buffer
    private static final int KEEP_BYTES = 64 << 10; // idle buffers bigger than this are given back
    private static final int MAX_REPLY_BYTES = 256 << 10; // stop serving a client with this much still to read

    private static final class Connection {
        final SocketChannel channel;
        SelectionKey key;
        ByteBuffer in = ByteBuffer.allocate(0); // unserved input is in[inStart, inEnd)
        int inStart, inEnd;
        int needed = 1; // bytes of input worth trying to serve again with
        Protocol.Replies out = new Protocol.Replies();
        ByteBuffer outView = ByteBuffer.wrap(out.data); // for sending from out.data
        boolean writing; // waiting to send replies, and so not reading
        boolean broken; // no longer serving requests: see Protocol.Outcome.BROKEN
        boolean ended; // the client will send nothing more

        Connection(SocketChannel channel) {
            this.channel = channel;
        }
    }

    private final Protocol protocol;
    private final Selector selector = Selector.open();
    private final ServerSocketChannel listener = ServerSocketChannel.open();

    private Server(Store store, int port) throws IOException {
        protocol = new Protocol(store);
        listener.setOption(StandardSocketOptions.SO_REUSEADDR, true);
        listener.bind(new InetSocketAddress("0.0.0.0", port), 1024);
        listener.configureBlocking(false);
        listener.register(selector, SelectionKey.OP_ACCEPT);
        System.out.println("ready " + listener.socket().getLocalPort());
    }

    private void run() throws IOException {
        while (true) selector.select(this::onReady);
    }

    private void onReady(SelectionKey key) {
        if (key.attachment() == null) {
            acceptAll();
            return;
        }
        var connection = (Connection) key.attachment();
        boolean open;
        try {
            open = advance(connection);
        } catch (IOException e) { // the client has gone
            open = false;
        }
        if (!open) close(connection.channel);
    }

    private void acceptAll() {
        try {
            for (SocketChannel channel; (channel = listener.accept()) != null; ) {
                try {
                    channel.configureBlocking(false);
                    channel.setOption(StandardSocketOptions.TCP_NODELAY, true);
                    var connection = new Connection(channel);
                    connection.key = channel.register(selector, SelectionKey.OP_READ, connection);
                } catch (IOException e) {
                    close(channel);
                }
            }
        } catch (IOException e) {
            System.err.println("accept: " + e);
        }
    }

    private static void close(SocketChannel channel) {
        try {
            channel.close();
        } catch (IOException e) {
            System.err.println("close: " + e);
        }
    }

    /** Returns false when the connection is finished with. */
    private boolean advance(Connection c) throws IOException {
        if (!c.writing) readSome(c);
        while (true) {
            boolean waitingForInput = serve(c);
            sendReplies(c);
            if (c.out.size() > 0) { // the client is slow to read: wait for it
                if (!c.writing) c.key.interestOps(SelectionKey.OP_WRITE);
                c.writing = true;
                return true;
            }
            if (waitingForInput) break;
        }
        if (c.ended) return false;
        if (c.writing) c.key.interestOps(SelectionKey.OP_READ);
        c.writing = false;
        // Closing at once could destroy the error reply on its way, so wait for the client to close.
        if (c.broken) c.channel.shutdownOutput();
        if (c.out.data.length > KEEP_BYTES) c.out = new Protocol.Replies();
        if (c.inStart == c.inEnd && c.in.capacity() > KEEP_BYTES) c.in = ByteBuffer.allocate(0);
        return true;
    }

    private static void readSome(Connection c) throws IOException {
        if (c.broken) c.inStart = c.inEnd; // discard it
        int held = c.inEnd - c.inStart;
        byte[] old = c.in.array();
        if (old.length < Math.max(c.needed, held + 1))
            c.in = ByteBuffer.allocate(Math.max(Math.max(c.needed, held + 1), INPUT_BYTES));
        if (held > 0 && (c.inStart > 0 || c.in.array() != old)) System.arraycopy(old, c.inStart, c.in.array(), 0, held);
        c.inStart = 0;
        c.inEnd = held;
        c.in.limit(c.in.capacity()).position(held);
        int n = c.channel.read(c.in);
        if (n < 0) c.ended = true;
        else c.inEnd += n;
    }

    /** Serves complete requests. Returns false if it stopped because too many replies are waiting. */
    private boolean serve(Connection c) {
        while (!c.broken) {
            if (c.out.size() >= MAX_REPLY_BYTES) return false;
            if (c.inEnd - c.inStart < c.needed) return true;
            switch (protocol.serveOne(c.in.array(), c.inStart, c.inEnd, c.out)) {
                case NEED_MORE -> {
                    c.needed = protocol.bytes;
                    return true;
                }
                case BROKEN -> c.broken = true;
                case DONE -> {
                    c.inStart += protocol.bytes;
                    c.needed = 1;
                }
            }
        }
        return true;
    }

    private static void sendReplies(Connection c) throws IOException {
        if (c.out.size() == 0) return;
        if (c.outView.array() != c.out.data) c.outView = ByteBuffer.wrap(c.out.data);
        c.outView.limit(c.out.end).position(c.out.start);
        while (c.outView.hasRemaining() && c.channel.write(c.outView) > 0) { }
        c.out.start = c.outView.position();
        if (c.out.size() == 0) c.out.clear();
    }

    public static void main(String[] args) throws IOException {
        Store store;
        if (args.length == 3 && args[1].equals("standard")) {
            store = new StandardStore(Long.parseLong(args[2]));
        } else if (args.length == 6 && args[1].equals("tuned")) {
            store = new TunedStore(Long.parseLong(args[2]), Integer.parseInt(args[3]), Integer.parseInt(args[4]),
                    Integer.parseInt(args[5]));
        } else {
            System.err.println("usage: Server <port> standard <budget>");
            System.err.println("       Server <port> tuned <budget> <slots> <max entries> <slot bytes>");
            System.exit(2);
            return;
        }
        new Server(store, Integer.parseInt(args[0])).run();
    }
}
