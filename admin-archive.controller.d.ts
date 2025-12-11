import { FastifyReply } from 'fastify';
import { AuthenticatedRequest } from '@mototrack-nx/shared';
export declare const getArchivedUsers: (req: AuthenticatedRequest, reply: FastifyReply) => Promise<void>;
export declare const getArchive: (req: AuthenticatedRequest, reply: FastifyReply) => Promise<void>;
export declare const restoreAccount: (req: AuthenticatedRequest, reply: FastifyReply) => Promise<void>;
export declare const purgeExpiredArchives: (req: AuthenticatedRequest, reply: FastifyReply) => Promise<void>;
export declare const deleteArchive: (req: AuthenticatedRequest, reply: FastifyReply) => Promise<void>;
//# sourceMappingURL=admin-archive.controller.d.ts.map