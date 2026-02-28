# Ticket Service — Bug Report

## 1. The Bug

Users are reporting two issues during high-demand launches:

1. More tickets are being sold than the allocated amount
2. Multiple users are receiving the same ticket numbers

The root cause is a **race condition** — when multiple users access and modify the same data at the same time with no lock or transaction to control the order.

These issues were in the `ticketService.ts` file were a dedicated connection to the database is missing for ticket booking.

Initially starting with the following code structure which is used for selecting event which the user is trying to book.

```typescript
const availableResult = await pool.query<TicketPool>(
  "SELECT * FROM ticket_pools WHERE event_id = $1",
  [eventId],
);
```

Here `pool.query()` was used which works independently thereby multiple users can run their queries simultaneously.
The INSERT and UPDATE queries also ran independently:

```typescript
await pool.query(
  "INSERT INTO issued_tickets (event_id, user_id, ticket_number)
  VALUES ($1, $2, $3)",
  [eventId, userId, ticketNumber],
);

await pool.query(
  "UPDATE ticket_pools SET available = available - $1
  WHERE event_id = $2",
  [quantity, eventId],
);
```

Since there is no lock for each transaction and users could enter between these steps simultaneously.
This will result in:

- All users will read the same available count at the same time.
- All users will calculate the `currentTotal = 0`.
- Users will get duplicate ticket numbers because all the users are creating tickets from the same `currentTotal`.
- If the transaction fails the INSERT still be saved to the database which lead to inconsistent data.
- If the INSERT succeeded and update failed , tickets would be issued but the available count would never decreses.

## Example:

50 users sent request for the "EVENT004" with 8 tickets each at the same time. The server read `available = 1500` and `currentTotal=0` for all 50 users simultaneously before anyone update it.

Here all 50 users calculate start from `ticket 1` and thereby all users will get tickets from `ticket 1` to `ticket 8`.

- Total requested = 400 tickets(50 users \* 8 tickets each)
- Total issued = 400
- Unique tickets = 8 (392 duplicate tickets)
- Available after = 1492 (should be 1100 — oversold by 392)

## 2. Reproducing the Bug

The reproduction code has been written on the `reproduce_bug.py` file using Python.
Python has simple libraries for sending simultaneous requests

Normal requests send one at a time, it won't trigger the bug.

- `aiohttp` sends HTTP requests without waiting for each one
- `asyncio` allows running many tasks simultaneously
  Using these libraries enabling hundreds of users calling the API at the same time.

This script behaves like 50 people trying to buy tickets at the same time, just like during a big event launch. The purpose is to intentionally trigger the bugs in the original code and show that they exist.

```
BUG REPRODUCTION SCRIPT
============================================================
Event          : EVENT004 (Comedy Night)
Total Users    : 50
Tickets each   : 8
Total requested: 400
Available      : 1500
============================================================

Sending simultaneous requests...

=== PURCHASE RESULTS ===
Successful purchases : 50
Total tickets issued : 400
Unique ticket numbers: 8

=== BUG REPORT ===
BUG 1 FOUND - Duplicate ticket numbers!
   Duplicate count  : 8
   Example          : [(1, 50), (2, 50), (3, 50), (4, 50), (5, 50)]

BUG 2 FOUND - Overselling detected!
   Total issued     : 400
   Unique tickets   : 8
   Oversold by      : 392 tickets

=== SUMMARY ===
Total issued : 400
Duplicates   : 392
```

These results confirmed both bugs were successfully triggered against the original codebase.
The original code with bug is in `src/ticketServiceWithBugs.ts` for reference.

## 3. The Fix

- All queries use the same dedicated connection so they stay inside the transaction.

1. Getting a Dedicated Connection

```typescript
const client = await pool.connect();
await client.query("BEGIN");
```

- Wrap all database operations in a single transaction.
- `BEGIN` tells the database that everything from this point is a part of one connection.
- After `pool.connect()` gets a single dedicated connection called client all queries now work through this one connection. It will keep them linked together as a unit.

2. Adding FOR UPDATE to SELECT

```typescript
const availableResult = await client.query<TicketPool>(
  "SELECT * FROM ticket_pools WHERE event_id = $1 FOR UPDATE",
  [eventId],
);
```

- Adding `FOR UPDATE` places a lock on the row which is accessed. No other user can access the same row until the transaction is finished.
- This prevent users from reading the same available count and calculating the same ticket number simultaneously.

3. Using client for INSERT and UPDATE

```typescript
await client.query(
  "INSERT INTO issued_tickets (event_id, user_id, ticket_number) VALUES ($1, $2, $3)",
  [eventId, userId, ticketNumber],
);
await client.query(
  "UPDATE ticket_pools SET available = available - $1 WHERE event_id = $2",
  [quantity, eventId],
);
```

- `client.query()` runs both `INSERT` and `UPDATE` inside the transaction so if anything goes wrong it will rolled back automatically.
- So it either succeeds together or gets rolled back together.

4. COMMIT

```typescript
await client.query("COMMIT");
```

- This is the final step that saves all changes to the database and release the lock.
- Without this step the transaction would never complete and no data would be saved.

5. ROLLBACK

```typescript
await client.query("ROLLBACK");
```

- If any error happened, `ROLLBACK` cancel all the changes made during the process.
- The database goes back to how it was before the process.

6. Client Release

```typescript
client.release();
```

- `client.release()` gives the connection back to the connection pool after the request is completed or failed.

## 4. Result

```BUG REPRODUCTION SCRIPT
============================================================
Event          : EVENT004 (Comedy Night)
Total Users    : 50
Tickets each   : 8
Total requested: 400
Available      : 1500
============================================================

Sending simultaneous requests...

=== PURCHASE RESULTS ===
Successful purchases : 50
Total tickets issued : 400
Unique ticket numbers: 400

=== BUG REPORT ===
Bug 1 - No duplicates found
   Try increasing CONCURRENT_USERS and run again

Bug 2 - No overselling found
   Try increasing CONCURRENT_USERS and run again

=== SUMMARY ===
Total issued : 400
Duplicates   : 0
```

## 5. Tradeoff

**Benefit of this approach**

Fix — SELECT FOR UPDATE with Transaction
For traffic this fix works perfectly. The lock only lasts for a few milliseconds per transaction so users barely notice the wait.

- Simple fix with minimal code changes.
- No duplicate tickets or overselling.
- ROLLBACK ensures database stays consistent if anything fails.

**Limitations:**

- Users queue up one at a time per event due to the row lock.
- At very high scale this becomes slow as everyone waits for their turn.

**For high scale project following is the best approach**

If the service needs to handle tens of thousands of users per second, a more performant approach would be using an atomic UPDATE that does the check and update in one single query:

```typescript
const result = await client.query(
  `UPDATE ticket_pools 
   SET available = available - $1 
   WHERE event_id = $2 AND available >= $1 
   RETURNING available, total`,
  [quantity, eventId],
);

if (result.rowCount === 0) {
  throw new Error("Not enough tickets available");
}
```
Instead of reading first then updating separately, this approach does both in one step — reducing the time the lock is held and allowing more users to go through quickly.

**Benefit of this approach:**

- No separate SELECT query needed
- Much less lock contention — lock is held for a shorter time
- Fewer round trips to the database

**Limitations of this approach:**

- Slightly harder to read and understand
- Ticket number calculation needs a different approach
- More complex to debug if something goes wrong
