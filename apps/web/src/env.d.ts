declare namespace App {
  interface Locals {
    /** Set by a page that rendered complete public content, which allows the CDN to cache it. */
    cacheable?: boolean;
  }
}
