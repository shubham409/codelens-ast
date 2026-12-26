/**
 * Frontend API client for calling authentication and checkout endpoints.
 */

export interface InvoicePreview {
  subtotal: number;
  discountedSubtotal: number;
  tax: number;
  total: number;
  country: string;
}

export interface CheckoutPayload {
  token: string;
  countryCode: string;
  items: Array<{ sku: string; description: string; unitPrice: number; quantity: number }>;
}

/**
 * Compute a local invoice preview before submitting checkout.
 */
export function formatCurrency(amount: number, currency = "USD"): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
  }).format(amount);
}

/**
 * Send a checkout request to the billing API with retry on 503 responses.
 */
export async function submitCheckoutOrder(
  baseUrl: string,
  payload: CheckoutPayload,
  maxRetries = 2
): Promise<InvoicePreview> {
  let attempt = 0;
  while (attempt <= maxRetries) {
    const response = await fetch(`${baseUrl}/api/checkout`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${payload.token}`,
      },
      body: JSON.stringify(payload),
    });
    if (response.ok) {
      return (await response.json()) as InvoicePreview;
    }
    if (response.status !== 503 || attempt === maxRetries) {
      throw new Error(`Checkout failed with status ${response.status}`);
    }
    attempt += 1;
  }
  throw new Error("Checkout retry loop exited unexpectedly");
}
