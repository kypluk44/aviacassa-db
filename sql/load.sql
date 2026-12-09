INSERT INTO cities(name) VALUES ('Нагрузочный город');
INSERT INTO airports
 SELECT i, chr(65+i/26)||chr(65+i%26)||'X', city_id FROM cities CROSS JOIN generate_series(1,50) i;
INSERT INTO airlines VALUES(1,'Нагрузочный перевозчик');
INSERT INTO aircraft SELECT i,1,40 FROM generate_series(1,40) i;
INSERT INTO aircraft_seats SELECT i,(i-1)/40+1,lpad(((i-1)%40+1)::text,2,'0'),CASE WHEN (i-1)%40<30 THEN 'economy' ELSE 'business' END
 FROM generate_series(1,1600) i;
INSERT INTO routes
 SELECT i,(1),1+(i-1)/49,1+((i-1)/49+1+(i-1)%49)%50 FROM generate_series(1,1000) i;
INSERT INTO flights
 SELECT i,1+(i-1)%1000,1+(i-1)%40,
        TIMESTAMPTZ '2030-01-01+03'+i*INTERVAL '20 minutes',
        TIMESTAMPTZ '2030-01-01+03'+i*INTERVAL '20 minutes'+INTERVAL '2 hours','scheduled'
 FROM generate_series(1,(10000 * :scale)) i;
INSERT INTO customers SELECT i,'Синтетический клиент '||i FROM generate_series(1,1000) i;
INSERT INTO passengers SELECT i,'SYN'||i FROM generate_series(1,(120000 * :scale)) i;
INSERT INTO bookings
 SELECT i,'B'||i,1+(i-1)%1000, CASE WHEN i%10=0 THEN 'cancelled' ELSE 'confirmed' END,
        TIMESTAMPTZ '2029-12-01+03'+i*INTERVAL '1 minute',NULL
 FROM generate_series(1,(80000 * :scale)) i;
INSERT INTO tickets
 SELECT i,'T'||i,1+(i-1)%(80000 * :scale),i,f.flight_id,40*(f.aircraft_id-1)+(i-1)/(10000 * :scale)+1,'economy',
        CASE WHEN (1+(i-1)%(80000 * :scale))%10=0 THEN 'cancelled' ELSE 'active' END,5000+(i%21)*100
 FROM generate_series(1,(120000 * :scale)) i JOIN flights f ON f.flight_id=1+(i-1)%(10000 * :scale);
INSERT INTO payments
 SELECT i,i,5000+(i%21)*100,'RUB',t,CASE WHEN i%10<>0 THEN t END,
       CASE WHEN i%10=0 THEN 'failed' ELSE 'completed' END
 FROM (SELECT i,TIMESTAMPTZ '2029-12-01+03'+i*INTERVAL '1 minute' AS t FROM generate_series(1,(80000 * :scale)) i) x;
INSERT INTO refunds
 SELECT i,i,500,'succeeded',paid_at+INTERVAL '1 day' FROM payments JOIN generate_series(1,(80000 * :scale)) i ON payment_id=i WHERE i%17=0 AND paid_at IS NOT NULL;
ANALYZE;
