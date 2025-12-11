import { errorHandler, prisma, touchDeviceOnline } from '@mototrack-nx/shared';
// Ingest GPS ping
export const ingestGpsPing = async (req, reply) => {
    try {
        const imei = req.headers['x-imei'];
        const secret = req.headers['x-device-secret'];
        if (!imei || !secret)
            return reply.code(401).send({ error: 'Missing device auth' });
        const vehicle = await prisma.vehicle.findUnique({ where: { imei } });
        if (!vehicle || vehicle.deviceSecret !== secret)
            return reply.code(401).send({ error: 'Invalid device creds' });
        const { lat, lng, speed, altitude, heading, sats, battery, ts } = req.body;
        if (lat == null || lng == null)
            return reply.code(400).send({ error: 'lat/lng required' });
        await prisma.gpsPing.create({
            data: {
                vehicleId: vehicle.id,
                lat,
                lng,
                speed,
                altitude,
                heading,
                satsUsed: sats.satsUsed,
                satsVisible: sats.satsVisible,
                battery,
                ts: ts ? new Date(ts) : new Date(),
            },
        });
        await touchDeviceOnline(imei); // mark device online in Redis
        // Optionally broadcast to websocket clients
        req.server.websocketServer?.clients.forEach((client) => {
            if (client.readyState === 1 &&
                client.subscribedVehicleId === vehicle.id) {
                client.send(JSON.stringify({
                    type: 'gps',
                    vehicleId: vehicle.id,
                    payload: { lat, lng, speed },
                }));
            }
        });
        reply.code(201).send({ success: true });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Unexpected error');
    }
};
// Get vehicle pings
export const getVehiclePings = async (req, reply) => {
    try {
        const { vehicleId } = req.params;
        const { from, to, limit = 500 } = req.query;
        const where = { vehicleId };
        if (from)
            where.ts = { gte: new Date(from) };
        if (to)
            where.ts = { lte: new Date(to) };
        const pings = await prisma.gpsPing.findMany({
            where,
            orderBy: { ts: 'desc' },
            take: Math.min(+limit, 5000),
        });
        reply.send({ data: pings });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Unexpected error');
    }
};
