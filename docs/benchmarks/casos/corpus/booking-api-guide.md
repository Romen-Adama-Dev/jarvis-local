# Booking API Integration Guide

## Overview

The booking API lets partners search rooms, create bookings and cancel them. All requests use
HTTPS and JSON. The current version is v2; version v1 will be switched off on 30 September 2027.

## Authentication

Each partner receives a client identifier and a secret. They are exchanged for an access token
that is valid for 60 minutes. Tokens cannot be refreshed: the partner asks for a new one.

## Rate limits

Every partner can make 120 requests per minute. When the limit is exceeded the API answers with
status code 429 and the header Retry-After tells how many seconds to wait.

Partners with a signed volume agreement get 600 requests per minute.

## Creating a booking

A booking needs the room identifier, the start and end times in UTC and the number of attendees.
The minimum length is 30 minutes and the maximum is 12 hours.

A new booking stays in the pending state for 15 minutes. If the payment is not confirmed in that
time, the booking is released.

## Cancelling

A booking is cancelled with a DELETE request. The refund depends on the cancellation policy of the
centre, which the API returns in the field refund_percentage.

## Webhooks

The API notifies changes with webhooks. If the partner does not answer with a 2xx status code, the
notification is retried five times over 24 hours. Each message is signed with HMAC-SHA256.

## Test environment

The sandbox has three fictional centres and its data is reset every night at 03:00 UTC. The card
number ending in 4242 is always accepted.
