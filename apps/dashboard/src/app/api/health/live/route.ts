import { NextResponse } from "next/server";

export function GET() {
  return NextResponse.json({ status: "healthy", service: "dashboard", version: "0.1.0" });
}

