/*
 * Bridges and networks that are being deleted and stay, because something
 * uses them (condition InUse, k4all-operator v0.8.0). Nothing with an
 * operator that does not write the condition.
 */

import { Alert, AlertTitle } from '@mui/material';
import React from 'react';
import { heldMessage } from '../../model/bridgeUse';
import { ClusterNetworkObject, NetworkBridgeObject } from '../../model/networkTypes';

export function HeldDeletes(props: {
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
}) {
  const held = [
    ...props.bridges.map(o => ({ o, what: 'Bridge' })),
    ...props.networks.map(o => ({ o, what: 'Network' })),
  ];
  return (
    <>
      {held.map(({ o, what }) => {
        const message = heldMessage(o);
        return message ? (
          <Alert key={`${what}/${o.metadata.name}`} severity="warning" sx={{ mb: 2 }}>
            <AlertTitle>
              {what} {o.metadata.name}: the delete waits, it is in use
            </AlertTitle>
            {message}. It goes by itself when nothing uses it any more. Do not take its finalizer
            off by hand: it is then removed at once, under what uses it.
          </Alert>
        ) : null;
      })}
    </>
  );
}
