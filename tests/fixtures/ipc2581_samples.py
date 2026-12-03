"""Synthetic IPC-2581 Rev A/B/C XML fixtures for unit testing."""

from __future__ import annotations


REV_C_MULTILAYER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 xmlns="http://webstds.ipc.org/2581" revision="C">
  <Content roleRef="Owner">
    <FunctionMode mode="ASSEMBLY"/>
    <StepRef name="TEST_4L_BOARD"/>
    <DictionaryLineDesc units="MILLIMETER">
      <EntryLineDesc id="LINE_02">
        <LineDesc lineWidth="0.20" lineEnd="ROUND"/>
      </EntryLineDesc>
    </DictionaryLineDesc>
    <DictionaryFillDesc units="MILLIMETER">
      <EntryFillDesc id="FILL_HOLLOW">
        <FillDesc fillProperty="HOLLOW"/>
      </EntryFillDesc>
      <EntryFillDesc id="FILL_SOLID">
        <FillDesc fillProperty="FILL"/>
      </EntryFillDesc>
    </DictionaryFillDesc>
    <DictionaryStandard units="MILLIMETER">
      <EntryStandard id="PAD_CIRCLE">
        <Circle diameter="1.2"/>
      </EntryStandard>
      <EntryStandard id="PAD_RECT">
        <RectCenter width="2.0" height="1.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_CORNER">
        <RectCorner lowerLeftX="-0.5" lowerLeftY="-0.25" upperRightX="1.5" upperRightY="0.75"/>
      </EntryStandard>
      <EntryStandard id="PAD_ROUNDRECT">
        <RectRound width="1.6" height="0.8" radius="0.2" upperLeft="true" upperRight="true" lowerLeft="false" lowerRight="false"/>
      </EntryStandard>
      <EntryStandard id="PAD_CHAMFER">
        <RectChamfer width="2.0" height="1.0" chamfer="0.25" upperLeft="true" lowerRight="true"/>
      </EntryStandard>
      <EntryStandard id="PAD_OVAL">
        <Oval width="1.8" height="0.9"/>
      </EntryStandard>
      <EntryStandard id="PAD_DONUT">
        <Donut shape="OCTAGON" outerDiameter="2.0" innerDiameter="0.8"/>
      </EntryStandard>
      <EntryStandard id="PAD_DIAMOND">
        <Diamond width="1.4" height="1.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_OCTAGON">
        <Octagon width="1.6" height="1.6" chamfer="0.3"/>
      </EntryStandard>
      <EntryStandard id="PAD_THERMAL">
        <Thermal shape="ROUND" outerDiameter="2.2" innerDiameter="1.2" spokeCount="4" spokeWidth="0.3" spokeStartAngle="45.0"/>
      </EntryStandard>
      <EntryStandard id="PAD_BUTTERFLY">
        <Butterfly shape="ROUND" diameter="1.5"/>
      </EntryStandard>
      <EntryStandard id="VIA_PAD">
        <Circle diameter="0.6"/>
      </EntryStandard>
    </DictionaryStandard>
    <DictionaryUser units="MILLIMETER">
      <EntryUser id="USER_POLY_PAD">
        <UserSpecial>
          <Polygon>
            <PolyBegin x="-0.5" y="-0.5"/>
            <PolyStepSegment x="0.5" y="-0.5"/>
            <PolyStepSegment x="0.8" y="0.5"/>
            <PolyStepSegment x="-0.5" y="0.5"/>
          </Polygon>
        </UserSpecial>
      </EntryUser>
      <EntryUser id="ECO1_HS">
        <UserSpecial>
          <RectCenter width="20.0" height="10.0"/>
        </UserSpecial>
      </EntryUser>
    </DictionaryUser>
  </Content>
  <Bom name="BOM_1">
    <BomHeader revision="1.0" assembly="TEST"/>
    <BomItem OEMDesignNumberRef="IC_REG" quantity="1" category="ELECTRICAL">
      <RefDes name="U1" packageRef="QFN_CUSTOM" layerRef="F.Cu" populate="true"/>
      <Characteristics category="ELECTRICAL">
        <Textual definitionSource="TEST" textualCharacteristicName="Value" textualCharacteristicValue="L9960T"/>
      </Characteristics>
    </BomItem>
  </Bom>
  <Ecad name="Design">
    <CadHeader units="MILLIMETER"/>
    <CadData>
      <Layer name="F.Mask" layerFunction="SOLDERMASK" polarity="POSITIVE" side="TOP"/>
      <Layer name="F.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="TOP"/>
      <Layer name="DIEL_1" layerFunction="DIELPREG" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="In1.Cu" layerFunction="CONDUCTOR" polarity="NEGATIVE" side="INTERNAL"/>
      <Layer name="DIEL_2" layerFunction="DIELCORE" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="In2.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="DIEL_3" layerFunction="DIELPREG" polarity="POSITIVE" side="INTERNAL"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <Layer name="B.Mask" layerFunction="SOLDERMASK" polarity="POSITIVE" side="BOTTOM"/>
      <Layer name="User.Eco1" layerFunction="DOCUMENT" polarity="POSITIVE" side="NONE"/>
      <Layer name="DRILL_THRU" layerFunction="DRILL" polarity="POSITIVE" side="ALL">
        <Span fromLayer="F.Cu" toLayer="B.Cu"/>
      </Layer>
      <Layer name="DRILL_BLIND" layerFunction="DRILL" polarity="POSITIVE" side="ALL">
        <Span fromLayer="F.Cu" toLayer="In1.Cu"/>
      </Layer>
      <Layer name="DRILL_BURIED" layerFunction="DRILL" polarity="POSITIVE" side="ALL">
        <Span fromLayer="In1.Cu" toLayer="In2.Cu"/>
      </Layer>
      <Layer name="ROUT_SLOTS" layerFunction="ROUT" polarity="POSITIVE" side="ALL">
        <Span fromLayer="F.Cu" toLayer="B.Cu"/>
      </Layer>
      <Stackup name="MainStackup" overallThickness="1.620" whereMeasured="MASK">
        <StackupGroup name="Group1" thickness="1.620">
          <!-- Intentionally out of order to verify sequence sorting -->
          <StackupLayer layerOrGroupRef="B.Cu" thickness="0.035" sequence="7"/>
          <StackupLayer layerOrGroupRef="B.Mask" thickness="0.010" sequence="8"/>
          <StackupLayer layerOrGroupRef="F.Mask" thickness="0.010" sequence="0"/>
          <StackupLayer layerOrGroupRef="F.Cu" thickness="0.070" sequence="1"/>
          <StackupLayer layerOrGroupRef="DIEL_1" thickness="0.200" sequence="2"/>
          <StackupLayer layerOrGroupRef="In1.Cu" thickness="0.035" sequence="3"/>
          <StackupLayer layerOrGroupRef="DIEL_2" thickness="1.060" sequence="4"/>
          <StackupLayer layerOrGroupRef="In2.Cu" thickness="0.035" sequence="5"/>
          <StackupLayer layerOrGroupRef="DIEL_3" thickness="0.165" sequence="6"/>
        </StackupGroup>
      </Stackup>
      <Step name="TEST_4L_BOARD" type="BOARD">
        <Datum x="0.0" y="0.0"/>
        <Profile>
          <Contour>
            <Polygon>
              <PolyBegin x="0.0" y="0.0"/>
              <PolyStepSegment x="50.0" y="0.0"/>
              <PolyStepSegment x="50.0" y="30.0"/>
              <PolyStepCurve x="40.0" y="40.0" centerX="40.0" centerY="30.0" clockwise="false"/>
              <PolyStepSegment x="0.0" y="40.0"/>
            </Polygon>
            <Cutout>
              <PolyBegin x="10.0" y="10.0"/>
              <PolyStepSegment x="15.0" y="10.0"/>
              <PolyStepSegment x="15.0" y="15.0"/>
              <PolyStepSegment x="10.0" y="15.0"/>
            </Cutout>
          </Contour>
        </Profile>
        <PadStackDef name="PS_PTH">
          <PadstackHoleDef name="H_PTH" diameter="0.8" platingStatus="PLATED" x="0.0" y="0.0"/>
          <PadstackPadDef layerRef="F.Cu" padUse="REGULAR">
            <Location x="0.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_CIRCLE"/>
          </PadstackPadDef>
          <PadstackPadDef layerRef="B.Cu" padUse="REGULAR">
            <Location x="0.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_CIRCLE"/>
          </PadstackPadDef>
        </PadStackDef>
        <PadStackDef name="PS_NPTH">
          <PadstackHoleDef name="H_NPTH" diameter="3.2" platingStatus="NONPLATED" x="0.0" y="0.0"/>
        </PadStackDef>
        <Package name="QFN_CUSTOM">
          <Pin number="1" electricalType="ELECTRICAL" type="SURFACE">
            <Location x="-2.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_RECT"/>
          </Pin>
          <Pin number="37" electricalType="ELECTRICAL" type="SURFACE">
            <Location x="0.0" y="0.0"/>
            <StandardPrimitiveRef id="PAD_CHAMFER"/>
          </Pin>
        </Package>
        <Component refDes="U1" packageRef="QFN_CUSTOM" layerRef="F.Cu" mountType="SMT">
          <Location x="25.0" y="20.0"/>
          <Xform rotation="90.0"/>
        </Component>
        <Component refDes="J1" packageRef="HDR_2" part="CONN_2" layerRef="F.Cu" mountType="THMT">
          <Location x="5.0" y="5.0"/>
        </Component>
        <LogicalNet name="VIN">
          <PinRef componentRef="U1" pin="1"/>
          <PinRef componentRef="J1" pin="1"/>
        </LogicalNet>
        <LogicalNet name="GND">
          <PinRef componentRef="U1" pin="37"/>
        </LogicalNet>
        <PhyNetGroup name="VOUT_GROUP">
          <PhyNet name="VOUT">
            <PhyNetPoint layerRef="F.Cu" x="30.0" y="20.0"/>
          </PhyNet>
        </PhyNetGroup>
        <LayerFeature layerRef="F.Mask">
          <Set>
            <Pad>
              <Location x="25.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_RECT"/>
              <PinRef componentRef="U1" pin="37"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="F.Cu">
          <Set net="VIN" polarity="POSITIVE" padUsage="TOEPRINT">
            <!-- Omit Location on U1.1 to test Package/Pin + Component transform resolution -->
            <Pad>
              <PinRef componentRef="U1" pin="1"/>
            </Pad>
            <Pad>
              <Location x="30.0" y="20.0"/>
              <Xform rotation="45.0"/>
              <StandardPrimitiveRef id="PAD_ROUNDRECT"/>
              <PinRef componentRef="U1" pin="2"/>
            </Pad>
            <Pad>
              <Location x="32.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_OVAL"/>
              <PinRef componentRef="U1" pin="3"/>
            </Pad>
            <Pad>
              <Location x="34.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_CORNER"/>
              <PinRef componentRef="U1" pin="4"/>
            </Pad>
            <Pad>
              <Location x="36.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_DONUT"/>
              <PinRef componentRef="U1" pin="5"/>
            </Pad>
            <Pad>
              <Location x="38.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_DIAMOND"/>
              <PinRef componentRef="U1" pin="6"/>
            </Pad>
            <Pad>
              <Location x="40.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_OCTAGON"/>
              <PinRef componentRef="U1" pin="7"/>
            </Pad>
            <Pad>
              <Location x="42.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_THERMAL"/>
              <PinRef componentRef="U1" pin="8"/>
            </Pad>
            <Pad>
              <Location x="44.0" y="20.0"/>
              <StandardPrimitiveRef id="PAD_BUTTERFLY"/>
              <PinRef componentRef="U1" pin="9"/>
            </Pad>
            <Pad>
              <Location x="46.0" y="20.0"/>
              <UserPrimitiveRef id="USER_POLY_PAD"/>
              <PinRef componentRef="U1" pin="10"/>
            </Pad>
            <Pad padstackDefRef="PS_PTH">
              <Location x="5.0" y="5.0"/>
              <StandardPrimitiveRef id="PAD_CIRCLE"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
            <Features>
              <Line startX="5.0" startY="5.0" endX="25.0" endY="20.0">
                <LineDescRef id="LINE_02"/>
              </Line>
              <Arc startX="25.0" startY="20.0" endX="30.0" endY="25.0" centerX="25.0" centerY="25.0" clockwise="false">
                <LineDesc lineWidth="0.35" lineEnd="ROUND"/>
              </Arc>
              <Arc startX="30.0" startY="25.0" endX="35.0" endY="20.0" centerX="30.0" centerY="20.0" clockwise="true">
                <LineDesc lineWidth="0.35" lineEnd="ROUND"/>
              </Arc>
              <Polyline>
                <PolyBegin x="10.0" y="25.0"/>
                <PolyStepSegment x="15.0" y="25.0"/>
                <PolyStepSegment x="15.0" y="30.0"/>
                <LineDesc lineWidth="0.25" lineEnd="ROUND"/>
              </Polyline>
            </Features>
          </Set>
          <Set polarity="POSITIVE">
            <!-- Omit net on U1.37 Set to verify LogicalNet propagation -->
            <Pad>
              <Location x="25.0" y="20.0"/>
              <Xform rotation="30.0"/>
              <StandardPrimitiveRef id="PAD_CHAMFER"/>
              <PinRef componentRef="U1" pin="37"/>
            </Pad>
          </Set>
          <Set net="GND" polarity="POSITIVE" geometryUsage="PLANE">
            <Features>
              <Contour>
                <Polygon>
                  <PolyBegin x="2.0" y="2.0"/>
                  <PolyStepSegment x="48.0" y="2.0"/>
                  <PolyStepSegment x="48.0" y="28.0"/>
                  <PolyStepSegment x="2.0" y="28.0"/>
                </Polygon>
                <Cutout>
                  <PolyBegin x="20.0" y="15.0"/>
                  <PolyStepSegment x="28.0" y="15.0"/>
                  <PolyStepSegment x="28.0" y="25.0"/>
                  <PolyStepSegment x="20.0" y="25.0"/>
                </Cutout>
              </Contour>
            </Features>
          </Set>
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
            <Pad>
              <Location x="26.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="In1.Cu">
          <!-- Inherits NEGATIVE polarity from Layer definition -->
          <Set net="GND">
            <Features>
              <Polygon>
                <PolyBegin x="4.0" y="4.0"/>
                <PolyStepSegment x="46.0" y="4.0"/>
                <PolyStepSegment x="46.0" y="26.0"/>
                <PolyStepSegment x="4.0" y="26.0"/>
              </Polygon>
            </Features>
          </Set>
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
            <Pad>
              <Location x="26.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
            <Pad>
              <Location x="27.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="In2.Cu">
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
            <Pad>
              <Location x="27.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="B.Cu">
          <Set net="VIN">
            <Pad padstackDefRef="PS_PTH">
              <Location x="5.0" y="5.0"/>
              <StandardPrimitiveRef id="PAD_CIRCLE"/>
              <PinRef componentRef="J1" pin="1"/>
            </Pad>
          </Set>
          <Set net="GND" padUsage="VIA">
            <Pad>
              <Location x="24.0" y="19.0"/>
              <StandardPrimitiveRef id="VIA_PAD"/>
            </Pad>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="DRILL_THRU">
          <Set net="VIN" geometry="PS_PTH">
            <Hole name="PTH1" diameter="0.8" platingStatus="PLATED" x="5.0" y="5.0"/>
          </Set>
          <Set net="GND">
            <Hole name="V_THRU" diameter="0.3" platingStatus="VIA" x="24.0" y="19.0"/>
          </Set>
          <Set>
            <Hole name="MNT1" diameter="3.2" platingStatus="NONPLATED" x="45.0" y="35.0"/>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="DRILL_BLIND">
          <Set net="GND">
            <Hole name="V_BLIND" diameter="0.2" platingStatus="VIA" x="26.0" y="19.0"/>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="DRILL_BURIED">
          <Set net="GND">
            <Hole name="V_BURIED" diameter="0.2" platingStatus="VIA" x="27.0" y="19.0"/>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="ROUT_SLOTS">
          <Set net="GND">
            <SlotCavity name="SLOT_SHIELD" platingStatus="PLATED">
              <Location x="8.0" y="5.0"/>
              <Xform rotation="90.0"/>
              <Oval width="1.6" height="0.8"/>
            </SlotCavity>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="User.Eco1">
          <Set>
            <Features>
              <Location x="25.0" y="20.0"/>
              <UserPrimitiveRef id="ECO1_HS"/>
            </Features>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""


MULTI_UNIT_REV_B_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 revision="B">
  <Content roleRef="Owner">
    <StepRef name="PANEL"/>
    <DictionaryStandard units="INCH">
      <EntryStandard id="STD_PAD_1X05">
        <RectCenter width="0.100" height="0.050"/>
      </EntryStandard>
    </DictionaryStandard>
  </Content>
  <Ecad name="Design">
    <CadHeader units="micron"/>
    <CadData>
      <Layer name="Top" layerFunction="CONDUCTOR" polarity="POSITIVE" side="TOP"/>
      <Layer name="Bottom" layerFunction="CONDUCTOR" polarity="POSITIVE" side="BOTTOM"/>
      <!-- No Stackup element: tests fallback stackup synthesis from Layer defs -->
      <Step name="UNIT_CELL" type="BOARD">
        <Component refDes="R1" packageRef="R0805" layerRef="Top">
          <Location x="5000.0" y="5000.0"/>
        </Component>
        <LayerFeature layerRef="Top">
          <Set net="SIG">
            <Pad>
              <Location x="5000.0" y="5000.0"/>
              <StandardPrimitiveRef id="STD_PAD_1X05"/>
              <PinRef componentRef="R1" pin="1"/>
            </Pad>
            <Features>
              <Line startX="5000.0" startY="5000.0" endX="15000.0" endY="5000.0">
                <LineDesc lineWidth="250.0"/>
              </Line>
            </Features>
          </Set>
        </LayerFeature>
      </Step>
      <Step name="PANEL" type="PANEL">
        <Profile>
          <Polygon>
            <PolyBegin x="0.0" y="0.0"/>
            <PolyStepSegment x="60000.0" y="0.0"/>
            <PolyStepSegment x="60000.0" y="30000.0"/>
            <PolyStepSegment x="0.0" y="30000.0"/>
          </Polygon>
        </Profile>
        <StepRepeat stepRef="UNIT_CELL" x="0.0" y="0.0" nx="2" ny="1" dx="25000.0" dy="0.0" angle="0.0" mirror="false"/>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""


REV_A_EDGE_CUTS_MISSING_THICKNESS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 revision="A">
  <Content roleRef="Owner">
    <StepRef name="MINIMAL_REV_A"/>
  </Content>
  <Ecad name="Design">
    <CadHeader units="INCH"/>
    <CadData>
      <Layer name="F.Cu" layerFunction="CONDUCTOR" side="TOP"/>
      <Layer name="DIEL" layerFunction="DIELECTRIC" side="INTERNAL"/>
      <Layer name="B.Cu" layerFunction="CONDUCTOR" side="BOTTOM"/>
      <Layer name="Edge.Cuts" layerFunction="BOARD_OUTLINE" side="ALL"/>
      <Layer name="ECO1" layerFunction="DOCUMENT" side="NONE"/>
      <Stackup name="NoThicknessStackup">
        <StackupLayer layerOrGroupRef="F.Cu" sequence="0"/>
        <StackupLayer layerOrGroupRef="DIEL" sequence="1"/>
        <StackupLayer layerOrGroupRef="B.Cu" sequence="2"/>
      </Stackup>
      <Step name="MINIMAL_REV_A" type="BOARD">
        <LayerFeature layerRef="Edge.Cuts">
          <Set>
            <Features>
              <RectCorner lowerLeftX="0.0" lowerLeftY="0.0" upperRightX="2.0" upperRightY="1.0"/>
            </Features>
          </Set>
        </LayerFeature>
        <LayerFeature layerRef="ECO1">
          <Set>
            <Features>
              <Location x="1.0" y="0.5"/>
              <Circle diameter="0.5"/>
            </Features>
          </Set>
        </LayerFeature>
      </Step>
    </CadData>
  </Ecad>
</IPC-2581>
"""
