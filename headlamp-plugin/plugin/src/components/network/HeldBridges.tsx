/*
 * Bridges that are being deleted and stay, because something uses them
 * (condition InUse, k4all-operator v0.8.0).
 */

import { Alert, AlertTitle } from '@mui/material';
import React from 'react';
import { heldMessage } from '../../model/bridgeUse';
import { NetworkBridgeObject } from '../../model/networkTypes';

export function HeldBridges(props: { bridges: NetworkBridgeObject[] }) {
  return (
    <>
      {props.bridges.map(b => {
        const message = heldMessage(b);
        return message ? (
          <Alert key={b.metadata.name} severity="warning" sx={{ mb: 2 }}>
            <AlertTitle>Bridge {b.metadata.name} is deleted, but still in use</AlertTitle>
            {message}. k4all-operator removes it from the nodes when nothing uses it any more.
          </Alert>
        ) : null;
      })}
    </>
  );
}
