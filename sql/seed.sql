INSERT INTO cities(name) VALUES ('Москва'),('Санкт-Петербург'),('Казань');
INSERT INTO airports
 SELECT v.id,v.code,c.city_id FROM (VALUES(1,'SVO','Москва'),(2,'LED','Санкт-Петербург'),(3,'KZN','Казань')) v(id,code,name) JOIN cities c USING(name);
INSERT INTO airlines VALUES(1,'Учебные авиалинии');
INSERT INTO aircraft VALUES(1,1,24);
INSERT INTO aircraft_seats SELECT i,1,'A'||lpad(i::text,2,'0'),'economy' FROM generate_series(1,24) i;
INSERT INTO routes VALUES(1,1,1,2),(2,1,1,3);
INSERT INTO flights
 SELECT i,1+(i%2),1,
   CASE WHEN i<=60 THEN CURRENT_DATE-INTERVAL '60 days'+i*INTERVAL '1 day'+INTERVAL '10 hours'
        ELSE CURRENT_DATE+(i-60)*INTERVAL '1 day'+INTERVAL '10 hours' END,
   CASE WHEN i<=60 THEN CURRENT_DATE-INTERVAL '60 days'+i*INTERVAL '1 day'+INTERVAL '12 hours'
        ELSE CURRENT_DATE+(i-60)*INTERVAL '1 day'+INTERVAL '12 hours' END,
   CASE WHEN i<=60 THEN 'arrived' ELSE 'scheduled' END
 FROM generate_series(1,100) i;
INSERT INTO fares VALUES(1,1,'economy',CURRENT_DATE-365,NULL,5000),(2,2,'economy',CURRENT_DATE-365,NULL,6000);
INSERT INTO baggage_tariffs VALUES(1,1,'checked');
INSERT INTO customers VALUES(1,'Учебный клиент');
INSERT INTO passengers SELECT i,'DEMO'||i FROM generate_series(1,600) i;
INSERT INTO bookings
 SELECT i,'DEMO'||i,1,CASE WHEN i%10=0 THEN 'cancelled' WHEN i%10=1 THEN 'pending' ELSE 'confirmed' END,
        CURRENT_DATE-INTERVAL '90 days'+i*INTERVAL '2 hours',
        CURRENT_DATE-INTERVAL '90 days'+i*INTERVAL '2 hours 15 minutes'
 FROM generate_series(1,400) i;
INSERT INTO tickets
 SELECT i,'DEMO'||i,b.booking_id,i,f.flight_id,1+(i-1)/60,'economy',
        CASE WHEN b.status='cancelled' THEN 'cancelled' ELSE 'active' END,
        CASE WHEN f.route_id=1 THEN 5000 ELSE 6000 END
 FROM generate_series(1,600) i JOIN bookings b ON b.booking_id=1+(i-1)%400
 JOIN flights f ON f.flight_id=1+(b.booking_id-1)%60
 AND i<=400;
-- Extra tickets belong to their order’s flight and use unoccupied seat numbers.
INSERT INTO tickets
 SELECT i,'DEMO'||i,b.booking_id,i,1+(b.booking_id-1)%60,13+(i-401)/60,'economy',
        CASE WHEN b.status='cancelled' THEN 'cancelled' ELSE 'active' END,t.price
 FROM generate_series(401,600) i JOIN bookings b ON b.booking_id=i-400
 JOIN tickets t ON t.ticket_id=i-400;
INSERT INTO baggage SELECT i,i,500,10 FROM generate_series(1,150) i;
INSERT INTO payments
 SELECT b.booking_id,b.booking_id,totals.total,'RUB',b.created_at,
        CASE WHEN b.status='confirmed' THEN b.created_at+INTERVAL '5 minutes' END,
        CASE WHEN b.status='confirmed' THEN 'completed' ELSE 'failed' END
 FROM bookings b CROSS JOIN LATERAL (
    SELECT SUM(t.price+COALESCE(g.price,0)) AS total FROM tickets t
    LEFT JOIN baggage g USING(ticket_id) WHERE t.booking_id=b.booking_id
 ) totals;
INSERT INTO refunds
 SELECT p.payment_id,p.payment_id,500,'succeeded',p.paid_at+INTERVAL '1 day'
 FROM payments p WHERE paid_at IS NOT NULL AND payment_id%7=0;
