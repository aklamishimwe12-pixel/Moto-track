import { FastifyRequest, FastifyReply } from 'fastify';
import { UserSignupBody } from '../../schemas/user.schema.js';
import { AuthenticatedRequest } from '@mototrack-nx/shared';
export declare const userSignup: (req: FastifyRequest<{
    Body: UserSignupBody;
}>, reply: FastifyReply) => Promise<void>;
export declare const loginController: (request: FastifyRequest<{
    Body: {
        identifier: string;
        password: string;
        loginMethod?: string;
    };
}>, reply: FastifyReply) => Promise<void>;
export declare const logoutController: (request: FastifyRequest, reply: FastifyReply) => Promise<void>;
export declare const refreshController: (req: FastifyRequest, reply: FastifyReply) => Promise<void>;
export declare const sendResetPasswordRequestLink: (req: FastifyRequest, res: FastifyReply) => Promise<void>;
export declare const ResetUserPassword: (req: FastifyRequest, res: FastifyReply) => Promise<void>;
export declare const ValidateResetPasswordToken: (req: FastifyRequest, res: FastifyReply) => Promise<void>;
export declare const checkUserProfile: (req: AuthenticatedRequest, res: FastifyReply) => Promise<void>;
export declare const verifyUserAccount: (req: FastifyRequest<{
    Body: {
        userId: string;
        code: string;
    };
}>, reply: FastifyReply) => Promise<void>;
export declare const regenerateVerificationCode: (req: FastifyRequest<{
    Body: {
        userId: string;
    };
}>, reply: FastifyReply) => Promise<void>;
//# sourceMappingURL=auth.controller.d.ts.map