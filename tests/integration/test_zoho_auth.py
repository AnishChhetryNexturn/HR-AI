import asyncio

from app.infrastructure.hrms.zoho.auth import ZohoAuthManager


async def main():
    auth_manager = ZohoAuthManager()

    print("Requesting Zoho access token...")

    token1 = await auth_manager.get_access_token()

    if not token1:
        raise RuntimeError("Access token was not received.")

    print("SUCCESS: Zoho access token acquired.")
    print("Token value: hidden for security.")

    print("\nTesting token caching...")

    token2 = await auth_manager.get_access_token()

    if token1 == token2:
        print("SUCCESS: Existing access token reused.")
    else:
        raise RuntimeError("Token caching test failed.")


if __name__ == "__main__":
    asyncio.run(main())