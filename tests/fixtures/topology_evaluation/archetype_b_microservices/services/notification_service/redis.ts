import Redis from "ioredis";

export const redisClient = new Redis("redis://redis-broker:6379/0");

