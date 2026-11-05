export function verifyToken(token: string): boolean {
  return token.length > 10;
}

export function signToken(userId: string): string {
  return `signed-${userId}-${Date.now()}`;
}

