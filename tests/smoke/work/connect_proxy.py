"""Minimal HTTPS (CONNECT) forward proxy for the work-profile CI check; logs each tunnel."""
import asyncio


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def handle(reader, writer):
    head = await reader.readuntil(b'\r\n\r\n')
    method, target, _ = head.split(b'\r\n', 1)[0].decode().split(' ', 2)
    if method != 'CONNECT':
        print(f'refused {method} {target}', flush=True)
        writer.write(b'HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n')
        await writer.drain()
        writer.close()
        return
    host, port = target.rsplit(':', 1)
    try:
        up_reader, up_writer = await asyncio.open_connection(host, int(port))
    except OSError as exc:
        print(f'failed CONNECT {target}: {exc}', flush=True)
        writer.write(b'HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n')
        await writer.drain()
        writer.close()
        return
    print(f'CONNECT {target}', flush=True)
    writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
    await writer.drain()
    await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))


async def main():
    server = await asyncio.start_server(handle, '0.0.0.0', 3128)
    print('proxy listening on 3128', flush=True)
    async with server:
        await server.serve_forever()


asyncio.run(main())
