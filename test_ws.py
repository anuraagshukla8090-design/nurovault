import asyncio
import websockets

async def test():
    try:
        async with websockets.connect('ws://127.0.0.1:8000/ws/events') as ws:
            print("Connected successfully!")
            await ws.send('{"action": "ping"}')
            response = await ws.recv()
            print("Received:", response)
    except Exception as e:
        print("Error:", e)

if __name__ == "__main__":
    asyncio.run(test())
