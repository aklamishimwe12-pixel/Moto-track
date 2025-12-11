import { errorHandler, prisma, } from '@mototrack-nx/shared';
import { UserArchiveService } from '../../services/user-archive.service.js';
export const getArchivedUsers = async (req, reply) => {
    try {
        const { page = 1, limit = 20, search } = req.query;
        const skip = (page - 1) * limit;
        // Fixed: Use proper Prisma filter types
        const where = search
            ? {
                OR: [
                    { email: { contains: search, mode: 'insensitive' } },
                    { username: { contains: search, mode: 'insensitive' } },
                    {
                        originalUserId: {
                            contains: search,
                            mode: 'insensitive',
                        },
                    },
                ],
            }
            : {};
        const [archives, total] = await Promise.all([
            prisma.userArchive.findMany({
                where,
                orderBy: { archivedAt: 'desc' },
                skip,
                take: limit,
                select: {
                    id: true,
                    originalUserId: true,
                    email: true,
                    username: true,
                    archivedAt: true,
                    deletionReason: true,
                    dataRetentionPeriod: true,
                },
            }),
            prisma.userArchive.count({ where }),
        ]);
        reply.send({
            success: true,
            _data: archives,
            pagination: {
                page: parseInt(page),
                limit: parseInt(limit),
                total,
                pages: Math.ceil(total / limit),
            },
        });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Failed to fetch archived users');
    }
};
export const getArchive = async (req, reply) => {
    try {
        const { archiveId } = req.params;
        const archive = await prisma.userArchive.findUnique({
            where: { id: archiveId },
            include: {
                vehicleArchives: {
                    select: {
                        id: true,
                        plateNumber: true,
                        vehicleType: true,
                        model: true,
                        imei: true,
                        gpsPingsCount: true,
                        subscriptionsCount: true,
                    },
                },
            },
        });
        if (!archive) {
            return errorHandler(reply, 404, 'Archive not found');
        }
        reply.send({
            success: true,
            _data: archive,
        });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Failed to fetch archive');
    }
};
export const restoreAccount = async (req, reply) => {
    try {
        const { archiveId } = req.params;
        const restoredUser = await UserArchiveService.restoreUser(archiveId);
        // Log restoration
        await prisma.log.create({
            data: {
                userId: restoredUser.userId,
                action: 'ACCOUNT_RESTORED_FROM_ARCHIVE',
                metadata: {
                    archiveId,
                    restoredAt: new Date().toISOString(),
                    restoredBy: req.user?.userId,
                },
            },
        });
        reply.send({
            success: true,
            message: 'Account restored successfully. User will need to reset their password.',
            _data: {
                userId: restoredUser.userId,
                email: restoredUser.email,
                temporaryPasswordRequired: true,
            },
        });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Failed to restore account');
    }
};
export const purgeExpiredArchives = async (req, reply) => {
    try {
        const purgedCount = await UserArchiveService.purgeExpiredArchives();
        reply.send({
            success: true,
            message: `Successfully purged ${purgedCount} expired archives.`,
            _data: { purgedCount },
        });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error
            ? error.message
            : 'Failed to purge expired archives');
    }
};
export const deleteArchive = async (req, reply) => {
    try {
        const { archiveId } = req.params;
        await prisma.$transaction([
            prisma.vehicleArchive.deleteMany({
                where: { userArchiveId: archiveId },
            }),
            prisma.userArchive.delete({
                where: { id: archiveId },
            }),
        ]);
        reply.send({
            success: true,
            message: 'Archive permanently deleted.',
        });
    }
    catch (error) {
        return errorHandler(reply, 500, error instanceof Error ? error.message : 'Failed to delete archive');
    }
};
