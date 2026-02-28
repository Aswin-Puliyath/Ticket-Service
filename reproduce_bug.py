import asyncio
import aiohttp
from collections import Counter

API_URL = "http://localhost:3000/purchase"
EVENT_ID = "EVENT004"  # Comedy Night - 1500 tickets, 0 sold (clean slate)
CONCURRENT_USERS = 50  # 50 users buying at the same time
QUANTITY = 8           # each user buys 8 tickets

async def purchase_tickets(session, user_id):
    payload = {
        "userId": f"user_{user_id}",
        "eventId": EVENT_ID,
        "quantity": QUANTITY
    }
    try:
        async with session.post(API_URL, json=payload) as response:
            result = await response.json()
            if result.get("success"):
                return result.get("tickets", [])
            else:
                return []
    except Exception as e:
        print(f"Request failed for user_{user_id}: {e}")
        return []

async def main():
    print("=" * 60)
    print("BUG REPRODUCTION SCRIPT")
    print("=" * 60)
    print(f"Event          : {EVENT_ID} (Comedy Night)")
    print(f"Total Users    : {CONCURRENT_USERS}")
    print(f"Tickets each   : {QUANTITY}")
    print(f"Total requested: {CONCURRENT_USERS * QUANTITY}")
    print(f"Available      : 1500")
    print("=" * 60)
    print("\nSending simultaneous requests...\n")

    # Send all requests at the same time
    async with aiohttp.ClientSession() as session:
        tasks = [purchase_tickets(session, i) for i in range(CONCURRENT_USERS)]
        results = await asyncio.gather(*tasks)

    all_tickets = []
    successful_purchases = 0

    for tickets in results:
        if tickets:
            all_tickets.extend(tickets)
            successful_purchases += 1

    # Check for duplicate ticket numbers
    ticket_counts = Counter(all_tickets)
    duplicates = {ticket: count for ticket, count in ticket_counts.items() if count > 1}
    unique_tickets = len(set(all_tickets))

    print(f"=== PURCHASE RESULTS ===")
    print(f"Successful purchases : {successful_purchases}")
    print(f"Total tickets issued : {len(all_tickets)}")
    print(f"Unique ticket numbers: {unique_tickets}")

    print(f"\n=== BUG REPORT ===")

    # Bug 1 - Duplicate ticket numbers
    if duplicates:
        print(f"BUG 1 FOUND - Duplicate ticket numbers!")
        print(f"   Duplicate count  : {len(duplicates)}")
        print(f"   Example          : {list(duplicates.items())[:5]}")
    else:
        print(f"Bug 1 - No duplicates found")
        print(f"   Try increasing CONCURRENT_USERS and run again")

    # Bug 2 - Overselling
    if len(all_tickets) != unique_tickets:
        print(f"\nBUG 2 FOUND - Overselling detected!")
        print(f"   Total issued     : {len(all_tickets)}")
        print(f"   Unique tickets   : {unique_tickets}")
        print(f"   Oversold by      : {len(all_tickets) - unique_tickets} tickets")
    else:
        print(f"\nBug 2 - No overselling found")
        print(f"   Try increasing CONCURRENT_USERS and run again")

    print(f"\n=== SUMMARY ===")
    print(f"Total issued : {len(all_tickets)}")
    print(f"Duplicates   : {len(all_tickets) - unique_tickets}")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(main())