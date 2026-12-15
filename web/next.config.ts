import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@combined-ws/contracts"],
};

export default nextConfig;
