import { USER_ROLES } from '../../constants/enums.js';
import bcrypt from 'bcrypt';
import { ACCOUNT_STATUS, VERIFICATION_STATUS, VERIFICATION_TYPE, } from '@prisma/client';
import { determineIdentifierType, validateUserLogin, validateUserSignup, } from '../../utils/validations/inputs.js';
import { getIpAddress, getLocationFromIp, } from '../../utils/iputils/fetch-ip.js';
import moment from 'moment';
import { addMinutes } from 'date-fns';
import crypto from 'crypto';
import { createSession, createUser, deleteSession, emailQueue, errorHandler, findSessionByToken, findUserByIdentifier, generateSessionId, generateUUIDToken, prisma, userTransformer, validatePassword, } from '@mototrack-nx/shared';
// Max reset requests per 30 minutes
const MAX_REQUESTS = 5;
export const userSignup = async (req, reply) => {
    try {
        const { firstname, lastname, email, phoneNumber, password, repeatPassword, role, birthdate, isSuperUser, address, gender, } = req.body;
        // Validate user input
        if (!validateUserSignup(req, reply))
            return;
        // Only parse birthdate if provided
        const birthdateObj = birthdate ? new Date(birthdate) : undefined;
        if (birthdateObj && isNaN(birthdateObj.getTime())) {
            return errorHandler(reply, 400, 'Invalid birthdate format');
        }
        if (!repeatPassword) {
            return errorHandler(reply, 400, 'You must confirm password!');
        }
        if (role && !Object.values(USER_ROLES).includes(role))
            return errorHandler(reply, 400, 'Invalid role');
        const normalizedEmail = email.toLowerCase();
        const username = normalizedEmail.split('@')[0];
        // Check duplicates
        const [existingEmail, existingPhone, existingUsername] = await Promise.all([
            prisma.user.findUnique({ where: { email: normalizedEmail } }),
            prisma.user.findFirst({ where: { phoneNumber } }),
            prisma.user.findFirst({ where: { username } }),
        ]);
        if (existingEmail)
            return errorHandler(reply, 400, 'Email already in use.');
        if (existingPhone)
            return errorHandler(reply, 400, 'Phone Number already in use.');
        if (existingUsername)
            return errorHandler(reply, 400, 'Username already in use.');
        // Build user object dynamically
        const userData = {
            username,
            email: normalizedEmail,
            phoneNumber,
            role: role || 'USER',
            isSuperUser: !!isSuperUser,
            password,
            status: ACCOUNT_STATUS.INACTIVE,
        };
        // Add optional fields only if provided
        if (firstname)
            userData.firstname = firstname;
        if (lastname)
            userData.lastname = lastname;
        if (birthdateObj)
            userData.birthdate = birthdateObj;
        if (address)
            userData.address = address;
        if (gender)
            userData.gender = gender;
        const newUser = await createUser(userData);
        // Generate verification code
        const verificationCode = Math.floor(100000 + Math.random() * 900000).toString();
        const expiresAt = addMinutes(new Date(), 15);
        await prisma.verification.create({
            data: {
                userId: newUser.userId,
                code: verificationCode,
                type: VERIFICATION_TYPE.EMAIL,
                expiresAt,
            },
        });
        const displayName = `${newUser.firstname || ''} ${newUser.lastname || ''}`.trim() || 'User';
        const verificationHTML = `
      <div style="font-family: Arial, sans-serif; line-height: 1.8; background-color: whitesmoke; padding: 20px; border-radius: 8px; color: #333;">
        <p>Hi ${displayName},</p>
        <p>Welcome to MotoTrack! Please use the verification code below to activate your account.</p>
        <p style="text-align: center; font-size: 24px; font-weight: bold; margin: 20px 0;">${verificationCode}</p>
        <p>If you did not sign up, you can safely ignore this email.</p>
        <p>Best regards,<br/><strong>The MotoTrack Team</strong></p>
      </div>
    `;
        await emailQueue.add('userVerification', {
            email: newUser.email,
            subject: 'Verify Your Account',
            customMessage: verificationHTML,
        });
        return reply.status(201).send({
            success: true,
            message: 'Signup successful. Check your email for verification code.',
            userId: newUser.userId,
        });
    }
    catch (error) {
        if (error.code === 'P2002') {
            return errorHandler(reply, 400, `Duplicate field: ${error.meta?.target?.join(', ')}`);
        }
        return errorHandler(reply, 500, error.message || 'Internal server error');
    }
};
export const loginController = async (request, reply) => {
    try {
        const { identifier, password } = request.body;
        const clientPlatform = request.headers['x-platform'];
        // Determine login method based on client platform
        let loginMethod;
        if (clientPlatform === 'android' || clientPlatform === 'ios') {
            // For mobile devices, loginMethod comes from request body
            loginMethod = request.body.loginMethod || determineIdentifierType(identifier);
        }
        else {
            // For other platforms, loginMethod comes from credentials (determined by identifier type)
            loginMethod = determineIdentifierType(identifier);
        }
        // Validate user input
        if (!validateUserLogin(request, reply))
            return;
        // Enhanced user lookup with phone number support
        const user = await findUserByIdentifier(identifier);
        if (!user) {
            return errorHandler(reply, 400, `Incorrect ${loginMethod} or password`);
        }
        const validPassword = await validatePassword(password, user.password);
        if (!validPassword) {
            return errorHandler(reply, 400, `Incorrect ${loginMethod} or password`);
        }
        if (user.status !== 'ACTIVE') {
            return errorHandler(reply, 400, 'Account not active');
        }
        // Admin security check
        if (user.role === 'ADMIN' &&
            (clientPlatform === 'ios' || clientPlatform === 'android')) {
            console.warn(`Admin attempted mobile login: ${user.email}`);
            return errorHandler(reply, 403, "You're not allowed to log in from mobile devices.");
        }
        // Check verification - support both phone and email verification
        const verification = await prisma.verification.findFirst({
            where: {
                userId: user.userId,
                status: 'COMPLETED',
                OR: [{ type: 'EMAIL' }, { type: 'PHONE' }],
            },
        });
        if (!verification) {
            // Check which type needs verification
            const emailVerification = await prisma.verification.findFirst({
                where: {
                    userId: user.userId,
                    type: 'EMAIL',
                    status: 'COMPLETED',
                },
            });
            const phoneVerification = await prisma.verification.findFirst({
                where: {
                    userId: user.userId,
                    type: 'PHONE',
                    status: 'COMPLETED',
                },
            });
            if (!emailVerification && !phoneVerification) {
                return errorHandler(reply, 403, 'Account not verified. Please verify your phone or email.');
            }
            else if (!emailVerification) {
                return errorHandler(reply, 403, 'Email not verified. Please verify your email address.');
            }
            else if (!phoneVerification) {
                return errorHandler(reply, 403, 'Phone number not verified. Please verify your phone number.');
            }
        }
        // 🔑 Get or generate deviceId
        const deviceId = request.headers['x-device-id'] ||
            request.cookies.deviceId ||
            generateSessionId();
        // Create sessions
        const shortToken = generateSessionId();
        const longToken = generateSessionId();
        // Set cookies
        const isProd = process.env.NODE_ENV === 'production';
        let emailToSend = false;
        let emailContent = '';
        // Get IP address and location details
        const ipAddress = getIpAddress(request);
        const locationData = await getLocationFromIp(ipAddress);
        const userAgent = request.headers['user-agent'] || '';
        // Fetch last login info for the user
        const lastLoginInfo = await prisma.userLoginInfo.findFirst({
            where: { userId: user.userId },
            orderBy: { createdAt: 'desc' },
        });
        const isNewDevice = !lastLoginInfo ||
            lastLoginInfo.ip !== locationData.ip ||
            lastLoginInfo.device !== userAgent;
        if (isNewDevice) {
            emailToSend = true;
            emailContent = `New ${loginMethod} login detected from IP: ${locationData.ip}, City: ${locationData.city}, Country: ${locationData.country_name}, Device: ${userAgent}, Login Time: ${moment(new Date()).format('DD, MMMM YYYY hh:mm:ss a')}`;
        }
        const firstName = user.firstname || '';
        const lastName = user.lastname || '';
        const displayName = `${firstName} ${lastName}`.trim() || 'User';
        // 🔐 Send login alert notification
        try {
            const { NotificationManager } = await import('@mototrack-nx/socket-server');
            await NotificationManager.getInstance().sendLoginAlert(user.userId, {
                ip: locationData.ip,
                device: userAgent,
                location: `${locationData.city}, ${locationData.country_name}`,
                timestamp: new Date(),
                isNewDevice: isNewDevice,
                loginMethod: loginMethod,
            });
            console.log(`✅ Login alert notification sent to user ${user.userId} via ${loginMethod}`);
        }
        catch (notificationError) {
            console.error('❌ Failed to send login alert notification:', notificationError);
        }
        // Send email if necessary (only in production)
        if (isProd && emailToSend) {
            const statusMessage = `
        <div style="background-color: #f4f4f4; padding: 20px;">
          <div style="max-width: 600px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);">
            <div style="padding: 20px;">
              <p style="text-align: center; font-size: 14px; margin-bottom: 20px;">
                Hello ${displayName},
              </p>
              <p style="text-align: center; font-size: 12px; color: #555;">
                ${emailContent}
              </p>
              <p style="text-align: center; font-size: 12px; color: #555; margin-top: 20px;">
                If this wasn't you, please contact support immediately.
              </p>
              <hr style="border: none; border-top: 2px dotted #4ab848; margin: 20px 0;">
              <p style="text-align: center; font-size: 11px; color: #555;">Best regards,</p>
              <p style="text-align: center; font-size: 11px; color: #555;">The MotoTrack Team</p>
            </div>
          </div>
        </div>
      `;
            await emailQueue.add('loginDetection', {
                email: user.email,
                subject: 'New Login Detected - MotoTrack Security Alert',
                customMessage: statusMessage,
            });
        }
        // Record login information
        await prisma.userLoginInfo.create({
            data: {
                userId: user.userId,
                ip: locationData.ip,
                network: locationData.network,
                version: locationData.version,
                city: locationData.city,
                country: locationData.country,
                latitude: locationData.latitude,
                longitude: locationData.longitude,
                device: userAgent,
                loginMethod: loginMethod,
            },
        });
        // 🔒 Create scoped sessions
        await createSession(shortToken, user.userId, deviceId, 'SHORT_TERM');
        await createSession(longToken, user.userId, deviceId, 'LONG_TERM');
        // Always return tokens for mobile (ios/android)
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            return reply.status(200).send({
                success: true,
                message: 'Login successful',
                deviceId,
                accessToken: shortToken,
                refreshToken: longToken,
                user: userTransformer(user),
            });
        }
        else {
            // Set cookies (short + long + deviceId)
            const cookieOptions = {
                httpOnly: true,
                secure: isProd,
                sameSite: 'none',
                domain: '.themototrack.com',
                path: '/',
            };
            reply
                .setCookie('_sta', shortToken, {
                ...cookieOptions,
                maxAge: 4 * 60 * 60,
            })
                .setCookie('_lta', longToken, {
                ...cookieOptions,
                maxAge: 3 * 24 * 60 * 60,
            })
                .setCookie('deviceId', deviceId, {
                httpOnly: false,
                sameSite: 'none',
                secure: isProd,
                domain: '.themototrack.com',
                path: '/',
                maxAge: 365 * 24 * 60 * 60,
            });
            return reply
                .status(200)
                .send({ success: true, message: 'Login successful', deviceId });
        }
    }
    catch (err) {
        return errorHandler(reply, 500, err instanceof Error ? err.message : 'Internal server error');
    }
};
export const logoutController = async (request, reply) => {
    try {
        const cookies = request.cookies || {};
        const shortToken = cookies._sta;
        const longToken = cookies._lta;
        if (!shortToken && !longToken) {
            return reply.status(400).send({
                success: false,
                message: 'No session found.',
            });
        }
        // Lookup sessions by token
        if (shortToken) {
            const session = await findSessionByToken(shortToken);
            if (session) {
                await deleteSession(session.userId, session.deviceId, session.token);
            }
        }
        if (longToken) {
            const session = await findSessionByToken(longToken);
            if (session) {
                await deleteSession(session.userId, session.deviceId, session.token);
            }
        }
        const isProd = process.env.NODE_ENV === 'production';
        // Clear cookies
        reply
            .clearCookie('_sta', {
            httpOnly: true,
            secure: isProd,
            sameSite: 'lax',
        })
            .clearCookie('_lta', {
            httpOnly: true,
            secure: isProd,
            sameSite: 'lax',
        })
            .clearCookie('deviceId', {
            httpOnly: false,
            secure: isProd,
            sameSite: 'lax',
        });
        return reply.status(200).send({
            success: true,
            message: 'Logout successful',
        });
    }
    catch (err) {
        console.error('Logout error:', err);
        return errorHandler(reply, 500, err instanceof Error ? err.message : 'Internal server error');
    }
};
export const refreshController = async (req, reply) => {
    try {
        // Only read refresh token from headers
        const refreshToken = req.headers['x-refresh-token'];
        if (!refreshToken) {
            return errorHandler(reply, 401, 'No refresh token provided');
        }
        // Lookup session
        const session = await findSessionByToken(refreshToken);
        if (!session || session.sessionType !== 'LONG_TERM') {
            return errorHandler(reply, 401, 'Invalid refresh token');
        }
        const { userId, deviceId } = session;
        // Invalidate old refresh token
        await deleteSession(userId, deviceId, refreshToken);
        const shortToken = generateSessionId();
        const longToken = generateSessionId();
        await createSession(shortToken, userId, deviceId, 'SHORT_TERM');
        await createSession(longToken, userId, deviceId, 'LONG_TERM');
        const isProd = process.env.NODE_ENV === 'production';
        const clientPlatform = req.headers['x-platform'];
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            // Mobile → return tokens in JSON
            return reply.status(200).send({
                success: true,
                message: 'Refreshed',
                deviceId,
                accessToken: shortToken,
                refreshToken: longToken,
            });
        }
        else {
            // Web → still use cookies
            const cookieOptions = {
                httpOnly: true,
                secure: isProd,
                sameSite: 'none',
                domain: '.themototrack.com',
                path: '/',
            };
            reply
                .setCookie('_sta', shortToken, {
                ...cookieOptions,
                maxAge: 4 * 60 * 60,
            })
                .setCookie('_lta', longToken, {
                ...cookieOptions,
                maxAge: 3 * 24 * 60 * 60,
            });
            return reply.status(200).send({ success: true, message: 'Refreshed' });
        }
    }
    catch (err) {
        console.error('Refresh error:', err);
        return errorHandler(reply, 500, 'Internal Server Error');
    }
};
export const sendResetPasswordRequestLink = async (req, res) => {
    try {
        const { email } = req.body;
        const clientPlatform = req.headers['x-platform']; // ios | android | web
        if (!email)
            return errorHandler(res, 400, 'Email is required.');
        const user = await prisma.user.findUnique({ where: { email } });
        if (!user) {
            return errorHandler(res, 400, 'No account found with this email address.');
        }
        if (user.role === 'ADMIN' &&
            (clientPlatform === 'ios' || clientPlatform === 'android')) {
            return errorHandler(res, 403, "You're not allowed to reset password via mobile.");
        }
        // Check if user exceeded reset attempts
        const recentRequests = await prisma.password_reset.findMany({
            where: {
                user_id: user.userId,
                createdAt: { gte: new Date(Date.now() - 30 * 60 * 1000) }, // last 30 mins
            },
        });
        if (recentRequests.length >= MAX_REQUESTS) {
            return errorHandler(res, 429, 'You have requested password resets too many times. Please wait before trying again.');
        }
        const expiresAt = new Date(Date.now() + 15 * 60 * 1000); // 15 mins
        let token;
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            // Secure 6-digit code
            token = crypto.randomInt(100000, 1000000).toString();
            // Store hashed code
            const hashedToken = await bcrypt.hash(token, 10);
            await prisma.password_reset.create({
                data: {
                    user_id: user.userId,
                    token: hashedToken,
                    expires_at: expiresAt,
                },
            });
        }
        else {
            // Web → UUID token
            token = generateUUIDToken();
            await prisma.password_reset.create({
                data: { user_id: user.userId, token, expires_at: expiresAt },
            });
        }
        // Compose email
        const displayName = `${user.firstname || ''} ${user.lastname || ''}`.trim() || 'User';
        const resetHTML = (resetLink, code) => {
            return `
        <div style="font-family: Arial; line-height: 1.6; background:#f4f7fb; padding:5px;">
          <div style="max-width:100%; margin:auto; background:#fff; border-radius:10px; overflow:hidden;">
            <div style="background:#3C52D9; padding:20px; text-align:center;">
              <h2 style="color:#fff; margin:0;">MotoTrack Password Reset</h2>
            </div>
            <div style="padding:20px;">
              <p>Hi <strong>${displayName}</strong>,</p>
              <p>${resetLink
                ? 'Click the button below to create a new password.'
                : 'Use the code below to reset it on your device.'}</p>
              ${resetLink
                ? `<div style="text-align:center; margin:25px 0;"><a href="${resetLink}" style="padding:12px 24px; background:#3C52D9; color:#fff; border-radius:6px; text-decoration:none;">Reset Password</a></div>`
                : `<div style="text-align:center; margin:25px 0;"><span style="font-size:28px; font-weight:bold; background:#f0f2ff; color:#3C52D9; padding:12px 20px; border-radius:6px;">${code}</span></div>`}
              <p style="font-size:14px; color:#777;">
                This ${resetLink ? 'link' : 'code'} will expire in 15 minutes.
              </p>
              <p style="font-size:14px; color:#777;">If you didn’t request this, ignore this email.</p>
              <p style="font-size:14px;">Thanks,<br/><strong>The MotoTrack Team</strong></p>
            </div>
          </div>
        </div>`;
        };
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            await emailQueue.add('passwordResetCode', {
                email: user.email,
                subject: 'MotoTrack Password Reset Code',
                customMessage: resetHTML(undefined, token),
            });
        }
        else {
            const resetLink = `${process.env.APP_URL}/reset-password/${token}`;
            await emailQueue.add('passwordResetLink', {
                email: user.email,
                subject: 'MotoTrack Password Reset Request',
                customMessage: resetHTML(resetLink),
            });
        }
        return res.status(200).send({
            success: true,
            message: 'If an account exists, a reset link/code has been sent.',
        });
    }
    catch (error) {
        return errorHandler(res, 500, error instanceof Error ? error.message : error);
    }
};
// Reset password endpoint
export const ResetUserPassword = async (req, res) => {
    try {
        const { newPassword, confirmPassword, token } = req.body;
        const clientPlatform = req.headers['x-platform'];
        if (!token)
            return errorHandler(res, 400, 'Reset code/token is required.');
        if (!newPassword || !confirmPassword)
            return errorHandler(res, 400, 'Passwords required.');
        if (newPassword !== confirmPassword)
            return errorHandler(res, 400, 'Passwords do not match.');
        let token_db;
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            // Verify hashed code
            const allCodes = await prisma.password_reset.findMany({
                where: { expires_at: { gte: new Date() } },
            });
            token_db = allCodes.find(async (t) => await bcrypt.compare(token, t.token));
            if (!token_db)
                return errorHandler(res, 400, 'Reset code invalid or expired.');
        }
        else {
            token_db = await prisma.password_reset.findUnique({ where: { token } });
            if (!token_db || token_db.expires_at < new Date())
                return errorHandler(res, 400, 'Reset token invalid or expired.');
        }
        const user = await prisma.user.findUnique({
            where: { userId: token_db.user_id },
        });
        if (!user)
            return errorHandler(res, 400, 'User not found.');
        const hashedPassword = await bcrypt.hash(newPassword, 10);
        await prisma.user.update({
            where: { userId: user.userId },
            data: { password: hashedPassword },
        });
        await prisma.password_reset.deleteMany({ where: { user_id: user.userId } });
        return res
            .status(200)
            .send({ success: true, message: 'Password reset successful.' });
    }
    catch (error) {
        return errorHandler(res, 500, error instanceof Error ? error.message : error);
    }
};
export const ValidateResetPasswordToken = async (req, res) => {
    try {
        const { token } = req.body;
        // Check if request token is provided
        if (!token) {
            return errorHandler(res, 400, 'Reset token is required.');
        }
        const existToken = await prisma.password_reset.findUnique({
            where: { token },
        });
        if (!existToken) {
            errorHandler(res, 400, 'Invalid password reset token.');
            return;
        }
        // Check if the token is expired
        if (existToken.expires_at < new Date()) {
            return errorHandler(res, 400, 'Password reset token has expired.');
        }
        const user = await prisma.user.findUnique({
            where: { userId: existToken.user_id },
        });
        if (!user) {
            errorHandler(res, 400, 'User not found.');
            return;
        }
        // Success message: You can reset your password now
        return res.send({
            success: true,
            title: 'Password Reset Successful',
            message: 'You can reset your password now.',
        });
    }
    catch (error) {
        return errorHandler(res, 500, error instanceof Error ? error.message : error);
    }
};
export const checkUserProfile = async (req, res) => {
    try {
        // request.user is injected by authGuard
        if (!req.user) {
            return errorHandler(res, 401, 'Unauthorized: no user in request.');
        }
        const reauthenticate = req.reauthenticate ?? false;
        const userData = userTransformer(req.user);
        return res.status(200).send({
            success: true,
            user: userData,
            reauthData: reauthenticate
                ? { reauthenticate, message: 'Session expired. Please log in again.' }
                : { reauthenticate: false },
        });
    }
    catch (error) {
        console.error('Error in checkUserProfile:', error);
        return errorHandler(res, 500, error instanceof Error ? error.message : error);
    }
};
export const verifyUserAccount = async (req, reply) => {
    try {
        const { userId, code } = req.body;
        if (!userId || !code) {
            return errorHandler(reply, 400, 'Missing fields !');
        }
        const verification = await prisma.verification.findFirst({
            where: { userId, code, status: VERIFICATION_STATUS.PENDING },
            orderBy: { createdAt: 'desc' },
        });
        if (!verification)
            return errorHandler(reply, 400, 'Invalid or expired verification code');
        if (new Date() > new Date(verification.expiresAt))
            return errorHandler(reply, 400, 'Verification code expired');
        // Mark verification as used
        await prisma.verification.update({
            where: { id: verification.id },
            data: { status: VERIFICATION_STATUS.COMPLETED, used: true },
        });
        // Activate user
        const user = await prisma.user.update({
            where: { userId },
            data: { status: ACCOUNT_STATUS.ACTIVE },
        });
        // 🔑 Get or generate deviceId
        const deviceId = req.headers['x-device-id'] ||
            req.cookies.deviceId ||
            generateSessionId();
        // Create sessions
        const shortToken = generateSessionId();
        const longToken = generateSessionId();
        // 🔒 Create scoped sessions
        await createSession(shortToken, user.userId, deviceId, 'SHORT_TERM');
        await createSession(longToken, user.userId, deviceId, 'LONG_TERM');
        const clientPlatform = req.headers['x-platform'];
        // Always return tokens for mobile (ios/android)
        if (clientPlatform === 'ios' || clientPlatform === 'android') {
            return reply.status(200).send({
                success: true,
                message: 'Account verified successfully',
                deviceId,
                accessToken: shortToken,
                refreshToken: longToken,
                user: userTransformer(user),
            });
        }
        else {
            return reply
                .status(200)
                .send({ success: true, message: 'Account verified successfully.' });
        }
    }
    catch (err) {
        console.error('User verification error:', err);
        return errorHandler(reply, 500, err instanceof Error ? err.message : 'Internal server error');
    }
};
export const regenerateVerificationCode = async (req, reply) => {
    try {
        const { userId } = req.body;
        if (!userId)
            return errorHandler(reply, 400, 'Missing userId');
        // Check if user exists
        const user = await prisma.user.findUnique({ where: { userId } });
        if (!user)
            return errorHandler(reply, 404, 'User not found');
        if (user.status === ACCOUNT_STATUS.ACTIVE) {
            return reply
                .status(400)
                .send({ success: false, message: 'Account already verified' });
        }
        // Generate new code
        const newCode = Math.floor(100000 + Math.random() * 900000).toString();
        // Expire previous pending codes (optional but recommended)
        await prisma.verification.updateMany({
            where: { userId, status: VERIFICATION_STATUS.PENDING },
            data: { status: VERIFICATION_STATUS.EXPIRED },
        });
        // Create new verification record
        const expiresAt = addMinutes(new Date(), 15); // expires in 15 min
        await prisma.verification.create({
            data: {
                userId,
                code: newCode,
                type: VERIFICATION_TYPE.EMAIL,
                status: VERIFICATION_STATUS.PENDING,
                expiresAt,
            },
        });
        const displayName = `${user.firstname || ''} ${user.lastname || ''}`.trim() || 'User';
        // Push to email queue (worker handles actual sending)
        const verificationHTML = `
      <div style="font-family: Arial, sans-serif; line-height: 1.8; background-color: whitesmoke; padding: 20px; border-radius: 8px; color: #333;">
        <p style="text-align: justify; margin: 0;">
          Hi ${displayName},
        </p>
        <p style="text-align: justify; margin-top: 10px;">
          Your new verification code is:
        </p>
        <p style="text-align: center; font-size: 24px; font-weight: bold; margin: 20px 0; letter-spacing: 2px;">
          ${newCode}
        </p>
        <p style="text-align: justify; margin-top: 10px;">
          This code expires in 15 minutes.
        </p>
        <p style="text-align: justify; margin-top: 20px;">
          Best regards,<br/>
          <strong>The MotoTrack Team</strong>
        </p>
      </div>
    `;
        await emailQueue.add('userVerification', {
            email: user.email,
            subject: 'Your new verification code',
            customMessage: verificationHTML,
        });
        return reply
            .status(200)
            .send({ success: true, message: 'New verification code sent via email' });
    }
    catch (err) {
        console.error('Regenerate verification error:', err);
        return errorHandler(reply, 500, err instanceof Error ? err.message : 'Internal server error');
    }
};
